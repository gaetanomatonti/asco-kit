"""Changing Apple Ads campaigns (asco/manage.py): every action is a plan read from Apple first, and the client
sends only the writes it was allowed."""
import argparse
import contextlib
import io
import json
import unittest
from unittest import mock

from asco import ads, cli, manage
from support import Answer, Home, Opener

TOKEN = {"access_token": "token-1", "token_type": "Bearer", "expires_in": 3600, "scope": "searchadsorg"}
CAMPAIGN = {"id": 11, "name": "US test", "status": "ENABLED", "budget": 2.0, "currency": "EUR"}
GROUPS = [{"id": 21, "name": "exact-core", "status": "ENABLED", "campaignId": 11,
           "bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bidStrategyGoal": "TAP", "bid": {"amount": "1.00", "currency": "EUR"}}}]
KEYWORDS = [{"id": 31, "text": "Sourdough  Timer", "matchType": "BROAD", "status": "ENABLED", "bid": {"amount": "1.00", "currency": "EUR"}},
            {"id": 32, "text": "sourdough timer", "matchType": "EXACT", "status": "ENABLED", "bid": None},
            {"id": 33, "text": "bread app", "matchType": "BROAD", "status": "PAUSED", "bid": None},
            {"id": 34, "text": "old one", "matchType": "BROAD", "status": "ENABLED", "deleted": True}]
NEGATIVES = [{"id": 41, "text": "free", "matchType": "EXACT", "campaignId": 11}]


class Changes(Home):
    def client(self, allow=(), writes=()):
        """A client whose reads answer from the fixtures above and whose writes get `writes` in order."""
        queue = list(writes)

        def answer(request):
            url = request["url"]
            if "appleid.apple.com" in url:
                return Answer(200, TOKEN)
            for path, rows in (("adgroups/query", GROUPS), ("negative-keywords/query", NEGATIVES), ("keywords/query", KEYWORDS)):
                if url.endswith(path):
                    return Answer(200, {"result": rows, "pagination": {"totalCount": len(rows)}})
            return queue.pop(0)

        self.opener = Opener(answer)
        return ads.Ads(self.ads_account(), opener=self.opener, sleep=lambda seconds: None, allow=allow)

    def sent(self):
        return [(r["method"], r["url"].split("/v1/")[1], json.loads(r["body"])) for r in self.opener.requests
                if "api.ads.apple.com" in r["url"] and not r["url"].endswith("/query")]

    def test_pausing_a_keyword_takes_every_match_of_it_unless_one_is_named(self):
        client = self.client()
        plan = manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="sourdough timer")
        self.assertEqual([(row["path"], row["body"]) for row in plan],
                         [("keywords/31", {"status": "PAUSED"}), ("keywords/32", {"status": "PAUSED"})])
        only = manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="sourdough timer", match="BROAD")
        self.assertEqual([row["path"] for row in only], ["keywords/31"])
        # What is already paused is left out, and so is a deleted keyword.
        self.assertEqual(manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="bread app"), [])
        with self.assertRaisesRegex(RuntimeError, "no keyword"):
            manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="old one")

    def test_pausing_the_campaign_or_an_ad_group(self):
        client = self.client()
        self.assertEqual([(row["path"], row["body"]) for row in manage.status_plan(client, CAMPAIGN, "PAUSED")],
                         [("campaigns/11", {"status": "PAUSED"})])
        self.assertEqual([row["path"] for row in manage.status_plan(client, CAMPAIGN, "PAUSED", adgroup="exact")],
                         ["adgroups/21"])
        self.assertEqual(manage.status_plan(client, CAMPAIGN, "ENABLED"), [])

    def test_bids_and_budgets_go_as_decimal_strings_and_have_a_ceiling(self):
        client = self.client()
        keyword = manage.bid_plan(client, CAMPAIGN, 1.5, keyword="sourdough timer", match="EXACT")
        self.assertEqual(keyword[0]["body"], {"bid": {"amount": "1.50", "currency": "EUR"}})
        # An ad group's bid is in its strategy, sent with the strategy's type and goal.
        group = manage.bid_plan(client, CAMPAIGN, 0.8)
        self.assertEqual(group[0]["body"], {"bidStrategy": {"bidStrategyType": "MANUAL_CPT", "bidStrategyGoal": "TAP",
                                                            "bid": {"amount": "0.80", "currency": "EUR"}}})
        self.assertEqual(manage.budget_plan(CAMPAIGN, 5)[0]["body"],
                         {"dailyBudget": {"value": {"amount": "5.00", "currency": "EUR"}}})
        self.assertEqual(manage.budget_plan(CAMPAIGN, 2.0), [])
        for wrong in (lambda: manage.bid_plan(client, CAMPAIGN, 30, keyword="sourdough timer"),
                      lambda: manage.budget_plan(CAMPAIGN, 200), lambda: manage.budget_plan(CAMPAIGN, 0)):
            with self.assertRaises(RuntimeError):
                wrong()
        self.assertEqual(manage.budget_plan(CAMPAIGN, 200, force=True)[0]["after"], "200.00")

    def test_adding_keywords_and_negatives_skips_what_is_already_there(self):
        client = self.client()
        plan = manage.add_plan(client, CAMPAIGN, ["Sourdough Timer", "rye starter", "rye  starter"], match="EXACT")
        self.assertEqual(plan[0]["body"], {"allowPartialSuccess": False, "items": [{"correlationId": 0, "data": {
            "adGroupId": 21, "text": "rye starter", "matchType": "EXACT", "status": "ENABLED"}}]})
        negative = manage.negative_plan(client, CAMPAIGN, ["free", "games"])
        self.assertEqual([item["data"] for item in negative[0]["body"]["items"]],
                         [{"campaignId": 11, "text": "games", "matchType": "EXACT", "status": "ENABLED"}])
        self.assertEqual(manage.negative_plan(client, CAMPAIGN, ["free"]), [])
        # A campaign's own negatives are those with no ad group: Apple's query needs that said.
        asked = [json.loads(r["body"])["filters"] for r in self.opener.requests if r["url"].endswith("negative-keywords/query")]
        self.assertIn({"field": "adGroupId", "operator": "IS_NULL"}, asked[-1])
        with self.assertRaises(RuntimeError):
            manage.add_plan(client, CAMPAIGN, ["x"], match="PHRASE")

    def test_amounts_that_are_not_plain_money_are_refused_even_forced(self):
        for wrong in ("nan", "inf", "-1", "0", "0.004", "1.005", "abc", float("nan")):
            with self.assertRaises(RuntimeError, msg=wrong):
                manage.budget_plan(CAMPAIGN, wrong, force=True)
            with self.assertRaises(RuntimeError, msg=wrong):
                manage.bid_plan(self.client(), CAMPAIGN, wrong, keyword="sourdough timer", force=True)
        # A bid that is already there, written another way, is no change.
        self.assertEqual(manage.bid_plan(self.client(), CAMPAIGN, "1.0", keyword="sourdough timer", match="BROAD"), [])

    def test_a_whole_name_or_an_id_wins_over_part_of_a_name(self):
        rows = [{"id": 1, "name": "brand IT"}, {"id": 2, "name": "brand"}, {"id": 3, "name": "group 1"}]
        self.assertEqual(manage.pick(rows, "Brand", "ad group", "x")["id"], 2)
        self.assertEqual(manage.pick(rows, "1", "ad group", "x")["id"], 1)
        self.assertEqual(manage.pick(rows, "IT", "ad group", "x")["id"], 1)
        with self.assertRaisesRegex(RuntimeError, "2 ad groups match"):
            manage.pick(rows, "bran", "ad group", "x")
        with self.assertRaisesRegex(RuntimeError, "0 ad groups match"):
            manage.pick(rows, "nope", "ad group", "x")

    def test_rows_of_another_campaign_are_dropped_and_only_manual_bids_change(self):
        stray = dict(GROUPS[0], id=99, name="stray", campaignId=12)
        auto = dict(GROUPS[0], bidStrategy={"bidStrategyType": "MAX_CONVERSIONS", "bidStrategyGoal": "INSTALL"})
        with mock.patch.object(ads.Ads, "query", return_value=[GROUPS[0], stray]):
            self.assertEqual([g["name"] for g in manage.adgroups(self.client(), 11)], ["exact-core"])
        with mock.patch.object(manage, "adgroups", return_value=manage.adgroups(self.client(), 11)[:0] or [
                {"id": 21, "name": "auto", "status": "ENABLED", "bid": 0.0, "currency": "EUR", "strategy": auto["bidStrategy"]}]):
            with self.assertRaisesRegex(RuntimeError, "not manual"):
                manage.bid_plan(self.client(), CAMPAIGN, 1)

    def test_adding_a_keyword_that_is_there_but_paused_says_so(self):
        with self.assertRaisesRegex(RuntimeError, "paused: bread app"):
            manage.add_plan(self.client(), CAMPAIGN, ["Bread App"], match="BROAD")

    def test_paths_that_are_not_plain_are_neither_reads_nor_allowed(self):
        client = self.client(allow=manage.WRITES)
        for method, path in (("POST", "campaigns?x=/query"), ("PUT", "campaigns/11?x=1"), ("PUT", "campaigns/.."),
                             ("PUT", "keywords/bulk-create"), ("PUT", "campaigns//11"), ("POST", "keywords/bulk-delete"),
                             ("GET", "campaigns/../orgs")):
            with self.assertRaises(ads.WriteRefused, msg=path):
                client.request(method, path, {})
        self.assertEqual(self.sent(), [])

    def test_a_write_is_sent_once_whatever_comes_back(self):
        for status, state in ((429, "failed"), (401, "failed"), (500, "unknown"), (503, "unknown")):
            client = self.client(allow=manage.WRITES, writes=[Answer(status, {}), Answer(200, {"result": {}})])
            results = manage.apply(client, manage.status_plan(client, CAMPAIGN, "PAUSED"))
            self.assertEqual((results[0]["state"], len(self.sent())), (state, 1), status)
        client = self.client(allow=manage.WRITES)
        plan = manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="sourdough timer")
        answers = iter([Answer(200, {"result": {}}), TimeoutError("timed out")])

        def flaky(request):
            if "appleid.apple.com" in request["url"]:
                return Answer(200, TOKEN)
            reply = next(answers)
            if isinstance(reply, Exception):
                raise reply
            return reply

        self.opener.answer = flaky
        results = manage.apply(client, plan)
        # The first change is reported done, the second as unknown: it may have landed.
        self.assertEqual([r["state"] for r in results], ["done", "unknown"])
        self.assertIn("may have been applied", results[1]["error"])

    def test_any_2xx_is_done_and_an_odd_bulk_answer_is_unknown(self):
        client = self.client(allow=manage.WRITES, writes=[Answer(204, {}), Answer(200, {"result": {"id": 1}}),
                                                          Answer(200, {"result": [{"correlationId": 0, "error": {"message": "bad"}}]})])
        self.assertEqual(manage.apply(client, manage.status_plan(client, CAMPAIGN, "PAUSED"))[0]["state"], "done")
        add = manage.add_plan(client, CAMPAIGN, ["rye starter"])
        self.assertEqual(manage.apply(client, add)[0]["state"], "unknown")
        self.assertEqual(manage.apply(client, add)[0]["state"], "failed")

    def args(self, action, **given):
        return argparse.Namespace(**{"action": action, "campaign": "US test", "terms": [], "adgroup": None, "keyword": None,
                                     "match": None, "amount": None, "force": False, "apply": False, "json": False, **given})

    def change(self, action, confirm=None, **given):
        """`asco ads <action>` on the campaign above: (exit code or error, stdout, stderr, what happened in order)."""
        client, events = self.client(allow=manage.WRITES, writes=[Answer(200, {"result": {}})] * 3), []

        def writer(account, plan):
            events.append("confirm: " + manage.describe(plan))
            if confirm:
                raise confirm
            return client

        out, err = io.StringIO(), io.StringIO()
        app = argparse.Namespace(id=9876543210, name="acme")
        with mock.patch.object(cli.campaigns, "campaigns", return_value=[CAMPAIGN]), \
                mock.patch.object(manage, "writer", writer), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.ads_change(self.args(action, **given), app, client)
            except RuntimeError as error:
                code = str(error)
        return code, out.getvalue(), err.getvalue(), events + [f"{m} {p}" for m, p, _ in self.sent()]

    def test_a_dry_run_sends_nothing_and_asks_nothing(self):
        code, out, _, events = self.change("budget", amount="5")
        self.assertIn("Dry run", out)
        self.assertEqual(events, [])

    def test_apply_confirms_first_naming_the_change_and_shows_it_even_with_json(self):
        code, out, err, events = self.change("budget", amount="5", apply=True, json=True)
        self.assertEqual(events, ["confirm: daily budget of campaign US test (EUR): 2.0 → 5.00", "PUT campaigns/11"])
        self.assertIn("2.0 → 5.00", err)
        self.assertEqual((code, json.loads(out)["results"][0]["state"]), (0, "done"))

    def test_a_refused_confirmation_sends_nothing_and_nothing_to_change_does_not_ask(self):
        code, _, _, events = self.change("pause", apply=True, confirm=RuntimeError("not confirmed"))
        self.assertEqual((code, events), ("not confirmed", ["confirm: campaign US test: ENABLED → PAUSED"]))
        self.assertEqual(self.change("enable", apply=True)[3], [])

    def test_a_word_the_action_does_not_read_is_refused_not_ignored(self):
        for action, given in (("pause", {"terms": ["sourdough timer"]}), ("pause", {"amount": "1"}),
                              ("budget", {"amount": "5", "keyword": "x"}), ("negative", {"terms": ["x"], "amount": "1"})):
            code, _, _, events = self.change(action, apply=True, **given)
            self.assertIn("doesn't take", code)
            self.assertEqual(events, [])

    def test_the_writer_is_built_only_after_the_confirmation(self):
        with mock.patch.object(manage.keys, "confirm", side_effect=RuntimeError("no")) as confirm, \
                mock.patch.object(ads, "Ads") as made:
            with self.assertRaises(RuntimeError):
                manage.writer(self.ads_account(), manage.budget_plan(CAMPAIGN, 5))
        self.assertIn("2.0 → 5.00", confirm.call_args.args[0])
        made.assert_not_called()

    def test_a_client_without_the_allowance_refuses_and_sends_nothing(self):
        client = self.client()
        plan = manage.status_plan(client, CAMPAIGN, "PAUSED")
        results = manage.apply(client, plan)
        self.assertEqual((results[0]["state"], self.sent()), ("failed", []))
        with self.assertRaises(ads.WriteRefused):
            self.client(allow=manage.WRITES).request("DELETE", "campaigns/11")
        with self.assertRaises(ads.WriteRefused):
            self.client(allow=manage.WRITES).request("POST", "campaigns", {})

    def test_applying_sends_the_plan_once_and_stops_at_the_first_failure(self):
        client = self.client(allow=manage.WRITES, writes=[Answer(200, {"result": {"id": 31}}), Answer(403, {"error": {
            "errors": [{"messageCode": "FORBIDDEN", "message": "no access"}]}})])
        plan = manage.status_plan(client, CAMPAIGN, "PAUSED", keyword="sourdough timer") + manage.budget_plan(CAMPAIGN, 5)
        results = manage.apply(client, plan)
        self.assertEqual([result["done"] for result in results], [True, False])
        self.assertIn("no access", results[1]["error"])
        self.assertEqual([(method, path) for method, path, _ in self.sent()], [("PUT", "keywords/31"), ("PUT", "keywords/32")])

    def test_a_bulk_answer_with_a_failed_item_is_a_failure(self):
        client = self.client(allow=manage.WRITES, writes=[Answer(200, {"result": [
            {"correlationId": 0, "success": False, "error": {"message": "duplicate keyword"}}]})])
        results = manage.apply(client, manage.add_plan(client, CAMPAIGN, ["rye starter"]))
        self.assertEqual((results[0]["done"], "duplicate keyword" in results[0]["error"]), (False, True))


if __name__ == "__main__":
    unittest.main()
