"""Changing Apple Ads campaigns (asco/manage.py): every action is a plan read from Apple first, and the client
sends only the writes it was allowed."""
import json
import unittest

from asco import ads, manage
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
        self.assertEqual(manage.budget_plan(CAMPAIGN, 200, force=True)[0]["after"], 200)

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

    def test_a_client_without_the_allowance_refuses_and_sends_nothing(self):
        client = self.client()
        plan = manage.status_plan(client, CAMPAIGN, "PAUSED")
        results = manage.apply(client, plan)
        self.assertEqual((results[0]["done"], self.sent()), (False, []))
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
