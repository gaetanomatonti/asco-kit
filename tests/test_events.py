"""asco/events.py and `asco events` without the network: App Store Connect's appEvents, appEventLocalizations,
placements and reviewSubmissions shaped like the OpenAPI specification 4.6.1 (read on 2026-12-10). Acme has a
draft challenge in en-US and it, with a card from the Asset Library and a details page uploaded the old way, and a
published event from the summer."""
import datetime
import json
import os
import unittest
import urllib.parse
from unittest import mock

from asco import asc, events
from support import Answer, Home, Opener, run

ACME = 9876543210
NOW = datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)
SCHEDULE = {"territories": ["USA", "ITA"], "publishStart": "2027-01-05T09:00:00Z",
            "eventStart": "2027-01-10T09:00:00Z", "eventEnd": "2027-01-24T21:00:00Z"}


def event(id, name, state, locales, schedules=(SCHEDULE,), badge="CHALLENGE"):
    return {"type": "appEvents", "id": id, "attributes": {
        "referenceName": name, "eventState": state, "badge": badge, "purpose": "KEEP_ACTIVE_USERS_INFORMED",
        "priority": "NORMAL", "deepLink": "https://acme.example/events/" + id, "primaryLocale": "en-US",
        "territorySchedules": list(schedules)},
        "relationships": {"localizations": {"data": [{"type": "appEventLocalizations", "id": f"{id}-{l}"}
                                                     for l in locales]}}}


class Connect:
    """Answers the requests events.py makes, keeps events, localizations and submissions, records every request."""

    def __init__(self):
        self.events = {"ev-1": event("ev-1", "Winter challenge", "READY_FOR_REVIEW", ("en-US", "it")),
                       "ev-0": event("ev-0", "Summer", "PUBLISHED", ("en-US",))}
        self.texts = {
            "ev-1-en-US": {"locale": "en-US", "name": "Snow sprint", "shortDescription": "Ten days, ten recipes",
                           "longDescription": "Cook a winter dish a day and climb the board."},
            "ev-1-it": {"locale": "it", "name": "Sprint sulla neve", "shortDescription": "Dieci giorni, dieci ricette",
                        "longDescription": "Una ricetta invernale al giorno."},
            "ev-0-en-US": {"locale": "en-US", "name": "Summer", "shortDescription": "Grill", "longDescription": "Grill."}}
        self.submissions = {}   # id: {"state", "items": [{"id", "kind", "target"}]}
        self.opener = Opener(self.answer)

    def writes(self):
        return [(r["method"], urllib.parse.urlsplit(r["url"]).path) for r in self.opener.requests if r["method"] != "GET"]

    def localization(self, id):
        return {"type": "appEventLocalizations", "id": id, "attributes": self.texts[id]}

    def answer(self, request):
        parts = urllib.parse.urlsplit(request["url"])
        path, query = parts.path, dict(urllib.parse.parse_qsl(parts.query))
        method = request["method"]
        body = json.loads(request["body"]) if request["body"] else None
        if method == "GET":
            if path == f"/v1/apps/{ACME}/appEvents":
                data = list(self.events.values())
                included = [self.localization(d["id"]) for e in data for d in e["relationships"]["localizations"]["data"]]
                return Answer(200, {"data": data, "included": included, "links": {}})
            if path.startswith("/v1/appEvents/") and path.endswith("/localizations"):
                found = self.events[path.split("/")[3]]["relationships"]["localizations"]["data"]
                return Answer(200, {"data": [self.localization(d["id"]) for d in found], "links": {}})
            if path == "/v1/appEventLocalizations/ev-1-en-US/placements":
                return Answer(200, {"data": [{"type": "appAssetLibraryPlacements", "id": "pl-1", "attributes": {
                    "placementType": "EVENT_CARD_ASSET", "placementGroup": "EVENT", "state": "PARENT_PREPARE_FOR_SUBMISSION"},
                    "relationships": {"image": {"data": {"type": "appAssetLibraryImages", "id": "img-card"}}}}],
                    "included": [{"type": "appAssetLibraryImages", "id": "img-card", "attributes": {
                        "referenceName": "Snow card", "state": "PREPARE_FOR_SUBMISSION", "imageAsset": {
                            "templateUrl": "https://is1-ssl.mzstatic.com/image/card/{w}x{h}bb.{f}",
                            "width": 1920, "height": 1080}}}], "links": {}})
            if path == "/v1/appEventLocalizations/ev-1-en-US/appEventScreenshots":
                return Answer(200, {"data": [{"type": "appEventScreenshots", "id": "sh-1", "attributes": {
                    "fileName": "details.png", "appEventAssetType": "EVENT_DETAILS_PAGE",
                    "assetDeliveryState": {"state": "COMPLETE"}, "imageAsset": {
                        "templateUrl": "https://is1-ssl.mzstatic.com/image/details/{w}x{h}bb.{f}",
                        "width": 1080, "height": 1920}}}]})
            if path.startswith("/v1/appEventLocalizations/"):
                return Answer(200, {"data": [], "links": {}})
            if path == "/v1/reviewSubmissions":
                found = [{"type": "reviewSubmissions", "id": i, "attributes": {"state": s["state"], "platform": "IOS"}}
                         for i, s in self.submissions.items() if s["state"] in query.get("filter[state]", "").split(",")]
                return Answer(200, {"data": found})
            if path.startswith("/v1/reviewSubmissions/") and path.endswith("/items"):
                items = self.submissions[path.split("/")[3]]["items"]
                return Answer(200, {"data": [{"type": "reviewSubmissionItems", "id": i["id"], "attributes": {
                    "state": "READY_FOR_REVIEW"}, "relationships": {
                    i["kind"]: {"data": {"type": i["kind"] + "s", "id": i["target"]} if i["target"] else None}}}
                    for i in items], "links": {}})
            if path == f"/v1/apps/{ACME}" or path.startswith("/lookup"):
                return Answer(200, {"data": {}})
            return Answer(404, {"errors": [{"title": "Not found", "detail": path}]})
        data = body["data"]
        if method == "POST" and path == "/v1/appEvents":
            id = f"ev-{len(self.events) + 1}"
            # A new event comes with an empty localization in its primary locale.
            locales = (data["attributes"]["primaryLocale"],) if data["attributes"].get("primaryLocale") else ()
            self.events[id] = event(id, data["attributes"]["referenceName"], "DRAFT", locales, schedules=())
            for l in locales:
                self.texts[f"{id}-{l}"] = {"locale": l, "name": None, "shortDescription": None, "longDescription": None}
            return Answer(201, {"data": self.events[id]})
        if method == "PATCH" and path.startswith("/v1/appEvents/"):
            self.events[data["id"]]["attributes"].update(data["attributes"])
            return Answer(200, {"data": self.events[data["id"]]})
        if method == "POST" and path == "/v1/appEventLocalizations":
            event_id = data["relationships"]["appEvent"]["data"]["id"]
            id = f"{event_id}-{data['attributes']['locale']}"
            if id in self.texts:
                return Answer(409, {"errors": [{"title": "Conflict", "detail": "locale exists"}]})
            self.texts[id] = {"name": None, "shortDescription": None, "longDescription": None, **data["attributes"]}
            self.events[event_id]["relationships"]["localizations"]["data"].append({"type": "appEventLocalizations", "id": id})
            return Answer(201, {"data": self.localization(id)})
        if method == "PATCH" and path.startswith("/v1/appEventLocalizations/"):
            self.texts[data["id"]].update(data["attributes"])
            return Answer(200, {"data": self.localization(data["id"])})
        if method == "POST" and path == "/v1/reviewSubmissions":
            id = f"rs-{len(self.submissions) + 1}"
            self.submissions[id] = {"state": "READY_FOR_REVIEW", "items": []}
            return Answer(201, {"data": {"type": "reviewSubmissions", "id": id}})
        if method == "POST" and path == "/v1/reviewSubmissionItems":
            submission = self.submissions[data["relationships"]["reviewSubmission"]["data"]["id"]]
            target = data["relationships"]["appEvent"]["data"]["id"]
            submission["items"].append({"id": f"it-{target}", "kind": "appEvent", "target": target})
            return Answer(201, {"data": {"type": "reviewSubmissionItems", "id": f"it-{target}"}})
        if method == "PATCH" and path.startswith("/v1/reviewSubmissions/"):
            self.submissions[data["id"]]["state"] = "WAITING_FOR_REVIEW"
            for item in self.submissions[data["id"]]["items"]:
                if item["kind"] == "appEvent":
                    self.events[item["target"]]["attributes"]["eventState"] = "WAITING_FOR_REVIEW"
            return Answer(200, {"data": {"type": "reviewSubmissions", "id": data["id"]}})
        return Answer(404, {"errors": [{"title": "Not found", "detail": path}]})


class Base(Home):
    def setUp(self):
        super().setUp()
        self.connect = Connect()

    def client(self, allow=()):
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.connect.opener, allow=allow)


class Reading(Base):
    def test_events_with_their_texts_in_one_request(self):
        found = events.events(self.client(), ACME)
        winter = events.find(found, "winter CHALLENGE")
        self.assertEqual(winter["id"], "ev-1")
        self.assertEqual(sorted(winter["locales"]), ["en-US", "it"])
        self.assertEqual(winter["locales"]["it"]["name"], "Sprint sulla neve")
        self.assertEqual(events.span(winter), (SCHEDULE["eventStart"], SCHEDULE["eventEnd"]))
        self.assertEqual(len([r for r in self.connect.opener.requests if r["method"] == "GET"]), 1)

    def test_find_names_what_there_is(self):
        found = events.events(self.client(), ACME)
        with self.assertRaisesRegex(RuntimeError, "'Winter challenge'"):
            events.find(found, "Spring")
        self.assertEqual(events.find(found, "ev-0")["referenceName"], "Summer")

    def test_media_from_the_asset_library_and_the_old_uploads(self):
        client = self.client()
        winter = events.find(events.events(client, ACME), "ev-1")
        shown = events.media(client, winter)
        self.assertEqual(shown["en-US"]["card"], {"kind": "image", "name": "Snow card", "state": "PARENT_PREPARE_FOR_SUBMISSION",
                                                  "source": "asset library"})
        self.assertEqual(shown["en-US"]["details"]["source"], "upload")
        self.assertEqual(shown["it"], {})
        self.assertEqual(events.ready(winter, shown), [])
        del shown["en-US"]["details"]
        self.assertEqual(events.ready(winter, shown), ["en-US: no details image or video"])

    def test_read_gives_a_proposal_apply_takes_back_unchanged(self):
        winter = events.find(events.events(self.client(), ACME), "ev-1")
        proposal = events.read(winter)
        self.assertEqual(proposal["id"], "ev-1")
        self.assertEqual(events.changes(proposal, winter), [])
        self.assertEqual(events.check(proposal, winter, now=NOW), ([], []))


class Checking(unittest.TestCase):
    def test_limits_and_values(self):
        problems, _ = events.check({"referenceName": "x" * 65, "badge": "PARTY", "deepLink": "acme-events",
                                    "colour": "red", "locales": {"it": {
                                        "name": "x" * 31, "shortDescription": "x" * 51, "longDescription": "x" * 121}}},
                                   now=NOW)
        self.assertEqual(problems, [
            "unknown field colour", "badge 'PARTY' isn't one of " + ", ".join(events.BADGES),
            "referenceName: 65 characters, over 64",
            "deepLink 'acme-events' isn't a URL (a universal link, or the app's own scheme)",
            "it: name is 31 characters, over 30", "it: shortDescription is 51 characters, over 50",
            "it: longDescription is 121 characters, over 120"])

    def test_schedules_app_store_connect_refuses(self):
        def problems(**changed):
            return events.check({"referenceName": "x", "territorySchedules": [{**SCHEDULE, **changed}]}, now=NOW)[0]
        self.assertEqual(problems(), [])
        self.assertEqual(problems(eventEnd="2027-02-15T09:00:00Z"), ["schedule 1: lasts 36 days, over 31"])
        self.assertEqual(problems(eventEnd="2027-01-09T09:00:00Z"), ["schedule 1: eventEnd is before eventStart"])
        self.assertEqual(problems(publishStart="2026-12-20T09:00:00Z"),
                         ["schedule 1: shows 21 days before it starts, over 14"])
        self.assertEqual(problems(publishStart="2027-01-11T09:00:00Z"), ["schedule 1: publishStart is after eventStart"])
        self.assertEqual(problems(territories=["US"]),
                         ["schedule 1: territories are App Store Connect's three-letter codes (USA, ITA, …)"])
        self.assertEqual(problems(eventStart="10 January"),
                         ["schedule 1: eventStart isn't an ISO 8601 time with its zone (2027-06-08T09:00:00Z)"])
        self.assertEqual(problems(publishStart="2026-11-20T09:00:00Z", eventStart="2026-11-25T09:00:00Z",
                                  eventEnd="2026-11-30T09:00:00Z"), ["schedule 1: already over"])

    def test_part_of_a_day_counts(self):
        problems, _ = events.check({"referenceName": "x", "territorySchedules": [
            {**SCHEDULE, "eventStart": "2027-01-10T09:00:00Z", "eventEnd": "2027-02-10T10:00:00Z"}]}, now=NOW)
        self.assertEqual(problems, ["schedule 1: lasts 32 days, over 31"])

    def test_malformed_proposals_are_problems_not_crashes(self):
        self.assertEqual(events.check(["x"])[0], ["the proposal isn't a JSON object"])
        problems, warnings = events.check({"referenceName": "x", "deepLink": 5, "purchaseRequirement": "FREE",
                                           "locales": {"it": "Sfida"}}, now=NOW)
        self.assertEqual(problems, ["deepLink isn't text", "it: an object of {name, shortDescription, longDescription}"])
        self.assertIn("purchaseRequirement 'FREE'", warnings[0])

    def test_an_event_in_review_takes_no_changes(self):
        current = {"referenceName": "x", "state": "IN_REVIEW", "locales": {}}
        problems, _ = events.check({"id": "ev", "badge": "PREMIERE"}, current, now=NOW)
        self.assertEqual(problems, ["the event is IN_REVIEW: App Store Connect takes no changes now"])

    def test_missing_texts_are_warnings_until_review(self):
        problems, warnings = events.check({"referenceName": "x", "primaryLocale": "en-US",
                                           "locales": {"it": {"name": "Sfida"}}}, now=NOW)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, ["it: no shortDescription, longDescription yet (App Review needs all three)",
                                    "no texts in the primary locale en-US"])


class Writing(Base):
    def test_a_new_event_updates_the_localization_app_store_connect_made(self):
        proposal = {"referenceName": "Spring cook-off", "badge": "COMPETITION", "primaryLocale": "en-US",
                    "purpose": "ATTRACT_NEW_USERS", "priority": "HIGH", "territorySchedules": [SCHEDULE],
                    "locales": {"en-US": {"name": "Cook-off", "shortDescription": "a", "longDescription": "b"},
                                "it": {"name": "Gara", "shortDescription": "c", "longDescription": "d"}}}
        lines = []
        found, event_id = events.apply(self.client(asc.APP_EVENTS), ACME, proposal, None, [], out=lines.append)
        self.assertEqual(event_id, "ev-3")
        self.assertEqual(len(found), 12)
        self.assertIn("new event 'Spring cook-off', created as a draft", lines[0])
        self.assertEqual(self.connect.writes(), [("POST", "/v1/appEvents"), ("PATCH", "/v1/appEventLocalizations/ev-3-en-US"),
                                                 ("POST", "/v1/appEventLocalizations")])
        created = json.loads(self.connect.opener.requests[0]["body"])["data"]
        self.assertEqual(created["relationships"]["app"]["data"], {"type": "apps", "id": str(ACME)})
        self.assertEqual(created["attributes"]["territorySchedules"], [SCHEDULE])
        self.assertEqual(self.connect.texts["ev-3-it"]["name"], "Gara")

    def test_a_change_sends_only_what_changed(self):
        client = self.client(asc.APP_EVENTS)
        winter = events.find(events.events(client, ACME), "ev-1")
        proposal = {"id": "ev-1", "priority": "HIGH", "badge": "CHALLENGE",
                    "locales": {"it": {"name": "Sprint di neve", "shortDescription": "Dieci giorni, dieci ricette"}}}
        found, _ = events.apply(client, ACME, proposal, winter, [winter], out=lambda line: None)
        self.assertEqual(found, [("event", "priority", "NORMAL", "HIGH"), ("it", "name", "Sprint sulla neve", "Sprint di neve")])
        self.assertEqual(self.connect.writes(), [("PATCH", "/v1/appEvents/ev-1"), ("PATCH", "/v1/appEventLocalizations/ev-1-it")])
        bodies = self.connect.opener.json_bodies()
        self.assertEqual(bodies[0]["data"]["attributes"], {"priority": "HIGH"})
        self.assertEqual(bodies[1]["data"]["attributes"], {"name": "Sprint di neve"})

    def test_a_new_event_can_t_take_a_name_one_has(self):
        found = events.events(self.client(), ACME)
        with self.assertRaisesRegex(RuntimeError, "already has an event called 'winter challenge' \\(ev-1\\)"):
            events.apply(None, ACME, {"referenceName": "winter challenge"}, None, found, out=lambda line: None)

    def test_a_failed_locale_names_the_event_already_created(self):
        self.connect.texts["ev-3-it"] = {"locale": "it"}  # App Store Connect answers 409 for it
        proposal = {"referenceName": "Spring", "locales": {"it": {"name": "Gara"}}}
        with self.assertRaisesRegex(RuntimeError, 'put "id": "ev-3" in the proposal'):
            events.apply(self.client(asc.APP_EVENTS), ACME, proposal, None, [], out=lambda line: None)

    def test_the_events_client_writes_nothing_else(self):
        client = self.client(asc.APP_EVENTS)
        for method, path in (("DELETE", "v1/appEvents/ev-1"), ("DELETE", "v1/appEventLocalizations/ev-1-it"),
                             ("POST", "v1/reviewSubmissions"), ("PATCH", "v1/appStoreVersions/v1")):
            with self.assertRaises(asc.WriteRefused):
                client.call(method, path, body={})
        review = self.client(asc.EVENT_REVIEW)
        for method, path in (("DELETE", "v1/reviewSubmissionItems/it-1"), ("PATCH", "v1/reviewSubmissionItems/it-1"),
                             ("PATCH", "v1/appEvents/ev-1")):
            with self.assertRaises(asc.WriteRefused):
                review.call(method, path, body={})


class Submitting(Base):
    def test_alone_in_a_new_submission(self):
        client = self.client(asc.EVENT_REVIEW)
        winter = events.find(events.events(client, ACME), "ev-1")
        plan = events.submit_plan(client, ACME, winter, [])
        self.assertEqual(plan, {"submission": None, "add": True, "problems": [], "warnings": []})
        self.assertEqual(events.submit(client, ACME, winter, plan), "rs-1")
        self.assertEqual(self.connect.writes(), [("POST", "/v1/reviewSubmissions"), ("POST", "/v1/reviewSubmissionItems"),
                                                 ("PATCH", "/v1/reviewSubmissions/rs-1")])
        self.assertEqual(self.connect.opener.json_bodies()[2]["data"]["attributes"], {"submitted": True})
        self.assertEqual(self.connect.events["ev-1"]["attributes"]["eventState"], "WAITING_FOR_REVIEW")

    def test_a_submission_left_with_the_event_in_it_is_reused(self):
        self.connect.submissions["rs-9"] = {"state": "READY_FOR_REVIEW",
                                            "items": [{"id": "it-ev-1", "kind": "appEvent", "target": "ev-1"}]}
        client = self.client(asc.EVENT_REVIEW)
        winter = events.find(events.events(client, ACME), "ev-1")
        plan = events.submit_plan(client, ACME, winter, [])
        self.assertEqual((plan["submission"], plan["add"]), ("rs-9", False))
        events.submit(client, ACME, winter, plan)
        self.assertEqual(self.connect.writes(), [("PATCH", "/v1/reviewSubmissions/rs-9")])

    def test_never_with_a_version_in_the_same_submission(self):
        self.connect.submissions["rs-9"] = {"state": "READY_FOR_REVIEW",
                                            "items": [{"id": "it-v", "kind": "appStoreVersion", "target": "v-1.3"}]}
        client = self.client(asc.EVENT_REVIEW)
        winter = events.find(events.events(client, ACME), "ev-1")
        plan = events.submit_plan(client, ACME, winter, [])
        self.assertIn("App Store Connect has an open submission with appStoreVersion", plan["problems"][0])
        with self.assertRaisesRegex(RuntimeError, "not ready for App Review"):
            events.submit(client, ACME, winter, plan)
        self.assertEqual(self.connect.writes(), [])


class Refusing(Base):
    def plan_with(self, *items, state="READY_FOR_REVIEW"):
        self.connect.submissions["rs-9"] = {"state": state, "items": list(items)}
        client = self.client(asc.EVENT_REVIEW)
        winter = events.find(events.events(client, ACME), "ev-1")
        return client, winter, events.submit_plan(client, ACME, winter, [])

    def test_an_item_of_a_kind_it_doesn_t_know(self):
        _, _, plan = self.plan_with({"id": "it-x", "kind": "somethingNew", "target": None})
        self.assertIn("something asco-kit doesn't know", plan["problems"][0])

    def test_another_event_in_the_open_submission(self):
        _, _, plan = self.plan_with({"id": "it-ev-0", "kind": "appEvent", "target": "ev-0"})
        self.assertIn("in-app event ev-0", plan["problems"][0])

    def test_a_submission_app_review_sent_back_is_reused(self):
        client, winter, plan = self.plan_with({"id": "it-ev-1", "kind": "appEvent", "target": "ev-1"},
                                              state="UNRESOLVED_ISSUES")
        self.assertEqual((plan["submission"], plan["add"], plan["problems"]), ("rs-9", False, []))
        events.submit(client, ACME, winter, plan)
        self.assertEqual(self.connect.writes(), [("PATCH", "/v1/reviewSubmissions/rs-9")])

    def test_a_submission_that_changed_since_the_dry_run(self):
        client, winter, plan = self.plan_with({"id": "it-ev-1", "kind": "appEvent", "target": "ev-1"})
        self.connect.submissions["rs-9"]["items"].append({"id": "it-v", "kind": "appStoreVersion", "target": "v-2"})
        with self.assertRaisesRegex(RuntimeError, "changed since the dry run"):
            events.submit(client, ACME, winter, plan)
        self.assertEqual(self.connect.writes(), [])

    def test_media_app_review_can_t_take_yet(self):
        winter = events.find(events.events(self.client(), ACME), "ev-1")
        shown = {"en-US": {"card": {"kind": "image", "state": "FAILED"}, "details": {"kind": "video", "state": "COMPLETE"}}}
        self.assertEqual(events.ready(winter, shown), ["en-US: the card's image is FAILED"])


class Placing(Base):
    def test_the_asset_library_places_on_an_event_s_localizations(self):
        from asco import assets
        where = assets.event_surface(self.client(), ACME, "Winter challenge")
        self.assertEqual(where["locales"], {"en-US": "ev-1-en-US", "it": "ev-1-it"})
        self.assertEqual(where["feature"], "IN_APP_EVENTS")
        body = assets.placement_body(where, "ev-1-it", {"kind": "image", "id": "img-card"}, "EVENT_CARD_ASSET", "EVENT")
        self.assertEqual(body["data"]["relationships"]["appEventLocalization"]["data"],
                         {"type": "appEventLocalizations", "id": "ev-1-it"})
        self.connect.events["ev-1"]["attributes"]["eventState"] = "IN_REVIEW"
        with self.assertRaisesRegex(RuntimeError, "is IN_REVIEW"):
            assets.event_surface(self.client(), ACME, "ev-1")
        self.assertEqual(assets.event_surface(self.client(), ACME, "ev-1", live=True)["locales"]["it"], "ev-1-it")


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n')
        self.connect = Connect()
        self.enterContext(mock.patch("asco.http.default_opener", lambda: self.connect.opener))

    def proposal(self, data):
        path = os.path.join(self.home, "event.json")
        with open(path, "w") as file:
            json.dump(data, file)
        return path

    def test_list_show_and_read(self):
        code, out, err = run("events", "list", "acme")
        self.assertEqual(code, 0, err)
        self.assertIn("Winter challenge", out)
        self.assertIn("2027-01-10 09:00", out)
        code, out, err = run("events", "show", "acme", "Winter challenge")
        self.assertEqual(code, 0, err)
        self.assertIn("name: Sprint sulla neve  [17/30]", out)
        self.assertIn("card: image Snow card (asset library", out)
        path = os.path.join(self.home, "winter.json")
        code, out, err = run("events", "read", "acme", "ev-1", "--out", path)
        self.assertEqual(code, 0, err)
        with open(path) as file:
            self.assertEqual(json.load(file)["locales"]["it"]["longDescription"], "Una ricetta invernale al giorno.")

    def test_check_offline_exits_1_on_problems(self):
        code, out, _ = run("events", "check", "acme", self.proposal({"referenceName": "x", "badge": "PARTY"}), "--offline")
        self.assertEqual(code, 1)
        self.assertIn("problem: badge 'PARTY'", out)

    def test_apply_and_submit_are_dry_runs_without_apply(self):
        code, out, err = run("events", "apply", "acme", self.proposal({"id": "ev-1", "priority": "HIGH"}))
        self.assertEqual(code, 0, err)
        self.assertIn("event priority: 'NORMAL' → 'HIGH'", out)
        self.assertIn("dry run", out)
        code, out, err = run("events", "submit", "acme", "ev-1")
        self.assertEqual(code, 0, err)
        self.assertIn("in a new review submission", out)
        self.assertEqual(self.connect.writes(), [])

    def test_submit_stops_on_what_app_review_needs(self):
        code, out, err = run("events", "submit", "acme", "Summer")
        self.assertEqual(code, 2)
        self.assertIn("problem: the event is PUBLISHED", out)
        self.assertIn("en-US: no card image or video", out)
        self.assertIn("not ready for App Review", err)

    def test_apply_needs_the_app_manager_key(self):
        code, _, err = run("events", "apply", "acme", self.proposal({"id": "ev-1", "priority": "HIGH"}), "--apply")
        self.assertEqual(code, 2)
        self.assertIn("no App Manager key", err)
        self.assertEqual(self.connect.writes(), [])


if __name__ == "__main__":
    unittest.main()
