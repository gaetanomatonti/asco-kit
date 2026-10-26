"""asco/testflight.py and `asco testflight` without the network: App Store Connect's builds and betaGroups shaped like
their answers for Acme on 2026-10-26 (1.2.0 builds 496 and 491 in the internal group only, 1.1.0 (466) with every
group; App Store Connect makes What to Test empty in en-US and it)."""
import json
import unittest
import urllib.parse
from unittest import mock

from asco import asc, testflight
from support import Answer, Home, Opener, run

ACME = 9876543210
GROUPS = [("g-int", "Internal", True, True), ("g-friends", "Friends", False, False), ("g-press", "Press", False, False)]


def build(id, version, number, day, external="READY_FOR_BETA_SUBMISSION", notes=None, groups=("g-int",), review=None,
          processing="VALID", expired=False):
    """One build and what its request includes about it."""
    notes = notes if notes is not None else {"en-US": "", "it": ""}
    item = {"type": "builds", "id": id, "attributes": {
        "version": number, "uploadedDate": f"{day}T10:46:12-07:00", "processingState": processing, "expired": expired},
        "relationships": {
            "preReleaseVersion": {"data": {"type": "preReleaseVersions", "id": f"v-{version}"}},
            "buildBetaDetail": {"data": {"type": "buildBetaDetails", "id": f"d-{id}"}},
            "betaAppReviewSubmission": {"data": {"type": "betaAppReviewSubmissions", "id": f"r-{id}"} if review else None},
            "betaBuildLocalizations": {"data": [{"type": "betaBuildLocalizations", "id": f"n-{id}-{l}"} for l in notes]},
            "betaGroups": {"data": [{"type": "betaGroups", "id": g} for g in groups]}}}
    included = [{"type": "preReleaseVersions", "id": f"v-{version}", "attributes": {"version": version, "platform": "IOS"}},
                {"type": "buildBetaDetails", "id": f"d-{id}", "attributes": {
                    "internalBuildState": "IN_BETA_TESTING", "externalBuildState": external}}]
    included += [{"type": "betaBuildLocalizations", "id": f"n-{id}-{l}", "attributes": {"locale": l, "whatsNew": t or None}}
                 for l, t in notes.items()]
    if review:
        included.append({"type": "betaAppReviewSubmissions", "id": f"r-{id}", "attributes": {"betaReviewState": review}})
    return item, included


def builds_answer(*built):
    included, seen = [], set()
    for _, extra in built:
        for i in extra:
            if (i["type"], i["id"]) not in seen:
                seen.add((i["type"], i["id"]))
                included.append(i)
    names = {g: n for g, n, *_ in GROUPS}
    included += [{"type": "betaGroups", "id": g, "attributes": {"name": names[g]}} for g in names]
    return {"data": [item for item, _ in built], "included": included}


ACME_BUILDS = builds_answer(
    build("b496", "1.2.0", "496", "2026-10-26"), build("b491", "1.2.0", "491", "2026-10-25"),
    build("b466", "1.1.0", "466", "2026-10-24", external="IN_BETA_TESTING", review="APPROVED",
          notes={"en-US": "Toppings", "it": "Salsine"}, groups=("g-int", "g-friends", "g-press")))
GROUPS_ANSWER = {"data": [{"type": "betaGroups", "id": g, "attributes": {
    "name": n, "isInternalGroup": internal, "hasAccessToAllBuilds": every, "publicLinkEnabled": not internal,
    "publicLink": None if internal else f"https://testflight.apple.com/join/{g}"}} for g, n, internal, every in GROUPS]}


def app_store_connect(request):
    path = urllib.parse.urlsplit(request["url"]).path
    if request["method"] == "GET":
        if path == "/v1/builds":
            return Answer(200, ACME_BUILDS)
        if path == f"/v1/apps/{ACME}/betaGroups":
            return Answer(200, GROUPS_ANSWER)
        if path == f"/v1/apps/{ACME}/betaAppLocalizations":
            return Answer(200, {"data": [{"type": "betaAppLocalizations", "id": l, "attributes": {"locale": l}}
                                         for l in ("en-US", "it")]})
        return Answer(404, {"errors": [{"title": "Not found", "detail": path}]})
    if path.endswith("/relationships/betaGroups"):
        return Answer(204)
    return Answer(201 if request["method"] == "POST" else 200, {"data": {}})


class Reading(Home):
    def client(self, allow=()):
        self.opener = Opener(app_store_connect)
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.opener, allow=allow)

    def test_builds_with_their_version_states_notes_and_groups_in_one_request(self):
        found = testflight.builds(self.client(), ACME)
        self.assertEqual(len(self.opener.requests), 1)
        self.assertEqual([(b["version"], b["build"], b["external"], b["groups"]) for b in found], [
            ("1.2.0", "496", "READY_FOR_BETA_SUBMISSION", ["Internal"]),
            ("1.2.0", "491", "READY_FOR_BETA_SUBMISSION", ["Internal"]),
            ("1.1.0", "466", "IN_BETA_TESTING", ["Friends", "Internal", "Press"])])
        self.assertEqual(found[0]["notes"], {"en-US": "", "it": ""})
        self.assertEqual(found[0]["note_ids"]["it"], "n-b496-it")
        self.assertEqual((found[2]["notes"]["it"], found[2]["review"], found[0]["review"]), ("Salsine", "APPROVED", ""))
        self.assertEqual(found[0]["uploaded"], "2026-10-26T10:46:12-07:00")

    def test_find_by_number_latest_or_version(self):
        found = testflight.builds(self.client(), ACME)
        self.assertEqual(testflight.find(found)["build"], "496")
        self.assertEqual(testflight.find(found, "466")["version"], "1.1.0")
        self.assertEqual(testflight.find(found, "latest", "1.1.0")["build"], "466")
        twice = found + [{**found[2], "version": "1.0.0", "build": "496", "id": "old"}]
        with self.assertRaises(RuntimeError):
            testflight.find(twice, "496")
        self.assertEqual(testflight.find(twice, "496", "1.0.0")["id"], "old")
        with self.assertRaises(RuntimeError):
            testflight.find(found, "999")

    def test_groups(self):
        found = testflight.groups(self.client(), ACME)
        self.assertEqual([(g["name"], g["internal"], g["all_builds"]) for g in found],
                         [("Internal", True, True), ("Friends", False, False), ("Press", False, False)])
        self.assertEqual(found[1]["public_link"], "https://testflight.apple.com/join/g-friends")


class Notes(Reading):
    def latest(self, allow=asc.BETA_NOTES):
        client = self.client(allow)
        found = testflight.builds(client, ACME)
        self.opener.requests.clear()
        return client, found

    def test_a_dry_run_sends_nothing(self):
        client, found = self.latest()
        plan = testflight.notes(client, found[0], "  Prova i nuovi salsine  ", ["it"])
        self.assertEqual(plan, [{"locale": "it", "before": "", "after": "Prova i nuovi salsine", "action": "update"}])
        self.assertEqual(self.opener.requests, [])

    def test_updates_the_locales_it_has_and_creates_the_others(self):
        client, found = self.latest()
        plan = testflight.notes(client, found[0], "Nuovi salsine", ["it", "de-DE"], apply=True)
        self.assertEqual([c["action"] for c in plan], ["update", "create"])
        patch, post = self.opener.requests
        self.assertEqual((patch["method"], urllib.parse.urlsplit(patch["url"]).path),
                         ("PATCH", "/v1/betaBuildLocalizations/n-b496-it"))
        self.assertEqual(json.loads(patch["body"])["data"]["attributes"], {"whatsNew": "Nuovi salsine"})
        body = json.loads(post["body"])["data"]
        self.assertEqual((post["method"], body["attributes"]["locale"], body["relationships"]["build"]["data"]["id"]),
                         ("POST", "de-DE", "b496"))

    def test_the_same_text_is_left_alone(self):
        client, found = self.latest()
        plan = testflight.notes(client, found[2], "Salsine", ["it"], apply=True)
        self.assertEqual(plan[0]["action"], "same")
        self.assertEqual(self.opener.requests, [])

    def test_refuses_what_cant_be_set(self):
        client, found = self.latest()
        expired = {**found[0], "expired": True}
        processing = {**found[0], "processing": "PROCESSING"}
        for target, text, locales in ((found[0], " ", ["it"]), (found[0], "x" * (testflight.MAX_NOTES + 1), ["it"]),
                                      (found[0], "ok", []), (expired, "ok", ["it"]), (processing, "ok", ["it"])):
            with self.assertRaises(RuntimeError):
                testflight.notes(client, target, text, locales, apply=True)
        self.assertEqual(self.opener.requests, [])

    def test_the_notes_client_writes_nothing_else(self):
        client, _ = self.latest()
        for method, path in (("POST", "v1/builds/b496/relationships/betaGroups"), ("PATCH", "v1/appStoreVersionLocalizations/x"),
                             ("DELETE", "v1/betaBuildLocalizations/n-b496-it"), ("PATCH", "v1/betaBuildLocalizations/x/y"),
                             ("PATCH", "v1/betaBuildLocalizations/")):
            with self.assertRaises(asc.WriteRefused):
                client.call(method, path, body={})


class Send(Notes):
    def test_external_groups_get_it_through_beta_app_review(self):
        client, found = self.latest(asc.BETA_GROUPS)
        every = testflight.groups(client, ACME)
        self.opener.requests.clear()
        plan = testflight.send(client, found[0], every, ["friends", "Press", "Internal"])
        self.assertEqual([g["name"] for g in plan["add"]], ["Friends", "Press"])
        self.assertEqual([(g["name"], why) for g, why in plan["skip"]], [("Internal", "already has it")])
        self.assertTrue(plan["review"])
        self.assertIn("no What to Test", plan["warnings"][0])
        self.assertEqual(self.opener.requests, [])
        testflight.send(client, found[0], every, ["friends", "Press"], apply=True)
        add, review = self.opener.requests
        self.assertEqual(urllib.parse.urlsplit(add["url"]).path, "/v1/builds/b496/relationships/betaGroups")
        self.assertEqual(json.loads(add["body"])["data"], [{"type": "betaGroups", "id": "g-friends"},
                                                           {"type": "betaGroups", "id": "g-press"}])
        self.assertEqual(json.loads(review["body"])["data"]["relationships"]["build"]["data"]["id"], "b496")

    def test_an_approved_build_needs_no_review_and_internal_groups_with_every_build_are_skipped(self):
        client, found = self.latest(asc.BETA_GROUPS)
        every = testflight.groups(client, ACME)
        no_access = [{**g, "groups": []} for g in found]
        plan = testflight.send(client, no_access[2], every, ["Internal", "Friends"])
        self.assertEqual([(g["name"], why) for g, why in plan["skip"]], [("Internal", "gets every build by itself")])
        self.assertFalse(plan["review"])

    def test_an_unknown_group_sends_nothing(self):
        client, found = self.latest(asc.BETA_GROUPS)
        every = testflight.groups(client, ACME)
        self.opener.requests.clear()
        with self.assertRaises(RuntimeError):
            testflight.send(client, found[0], every, ["Friends", "Familia"], apply=True)
        self.assertEqual(self.opener.requests, [])


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n')
        self.opener = Opener(app_store_connect)
        self.enterContext(mock.patch("asco.http.default_opener", lambda: self.opener))

    def test_builds_and_show(self):
        code, out, err = run("testflight", "builds", "acme")
        self.assertEqual(code, 0, err)
        self.assertIn("466", out)
        code, out, err = run("testflight", "show", "acme", "--json")
        data = json.loads(out)
        self.assertEqual((data["build"], data["previous"]["build"]), ("496", "491"))

    def test_notes_and_send_are_dry_runs_without_apply(self):
        code, _, err = run("testflight", "notes", "acme", "496", "Prova gli salsine")
        self.assertEqual(code, 2)
        self.assertIn("say which with --locale", err)  # en-US and it: one text can't be both
        code, out, err = run("testflight", "notes", "acme", "496", "Prova gli salsine", "--locale", "it")
        self.assertEqual(code, 0, err)
        self.assertIn("dry run", out)
        self.assertIn("it: update", out)
        code, out, err = run("testflight", "send", "acme", "latest", "--group", "Friends")
        self.assertEqual(code, 0, err)
        self.assertIn("add to Friends (external)", out)
        self.assertEqual({r["method"] for r in self.opener.requests}, {"GET"})

    def test_apply_needs_the_app_manager_key(self):
        code, _, err = run("testflight", "notes", "acme", "496", "Prova", "--locale", "it", "--apply")
        self.assertEqual(code, 2)
        self.assertIn("no App Manager key", err)
        self.assertEqual({r["method"] for r in self.opener.requests}, {"GET"})


if __name__ == "__main__":
    unittest.main()
