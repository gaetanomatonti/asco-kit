"""asco/listing.py without the network: a stand-in for App Store Connect shaped like its real answers for
Acme 1.1.0 (read on 2026-10-21: JSON:API documents, appStoreState on versions and app infos, an
APP_IPHONE_DUO screenshot set, no build attached yet). Ported with listing.py from Acme."""
import json
import unittest

from asco import asc, listing
from support import Answer, Home, Opener

ACME = 9876543210


class StandIn:
    """Answers the calls listing.py makes and records them."""

    def __init__(self, locales=("en-US", "it"), version="1.1.0", first=False):
        self.calls = []
        self.version, self.first = version, first
        self.info = {l: {"name": f"Acme {l}", "subtitle": "Plate Recipes & Topping Maker",
                         "privacyPolicyUrl": "https://example.com/privacy", "privacyChoicesUrl": None}
                     for l in locales}
        self.text = {l: {"description": "A sourdough.", "keywords": "sourdough,dessert", "promotionalText": None,
                         "whatsNew": None, "marketingUrl": "https://example.com",
                         "supportUrl": "https://example.com/support"} for l in locales}

    def get(self, path, params=None):
        status, body = self.call("GET", path, params)
        if status != 200:
            raise RuntimeError(f"GET {path}: {status}")
        return body

    def call(self, method, path, params=None, body=None):
        self.calls.append((method, path, params, body))
        if method == "GET":
            return self.answer(path, params or {})
        kind = path.split("/")[1]
        store = self.info if kind == "appInfoLocalizations" else self.text
        if method == "PATCH":
            locale = path.split("/")[-1].split("-", 1)[1]
            store[locale].update(body["data"]["attributes"])
            return 200, {"data": body["data"]}
        if method == "POST":
            attributes = dict(body["data"]["attributes"])
            locale = attributes.pop("locale")
            if locale in store:
                return 409, {"errors": [{"title": "The provided entity includes an attribute with a value that has already been used",
                                         "detail": f"Entity with locale: {locale} already exists. Try updating."}]}
            store[locale] = attributes
            if kind == "appInfoLocalizations":
                # As App Store Connect does: a new app info localization brings an empty version localization.
                self.text.setdefault(locale, {field: None for field in ("description", "keywords", "promotionalText",
                                                                        "whatsNew", "marketingUrl", "supportUrl")})
            return 201, {"data": {"type": kind, "id": "new"}}
        return 405, {"errors": [{"title": "Not allowed", "detail": method}]}

    def answer(self, path, params):
        if path == f"v1/apps/{ACME}":
            return 200, {"data": {"type": "apps", "id": str(ACME), "attributes": {
                "bundleId": "com.example.acme", "primaryLocale": "en-US"}}}
        if path.endswith("/appStoreVersions"):
            versions = [{"type": "appStoreVersions", "id": "version-1", "attributes": {
                "versionString": self.version, "appStoreState": "PREPARE_FOR_SUBMISSION",
                "appVersionState": "PREPARE_FOR_SUBMISSION"}}]
            if not self.first and "filter[appStoreState]" not in params:
                versions.append({"type": "appStoreVersions", "id": "version-0", "attributes": {
                    "versionString": "1.0.0", "appStoreState": "READY_FOR_SALE", "appVersionState": "READY_FOR_DISTRIBUTION"}})
            return 200, {"data": versions}
        if path.endswith("/appInfos"):
            return 200, {"data": [
                {"type": "appInfos", "id": "info-live", "attributes": {"appStoreState": "READY_FOR_SALE",
                                                                     "state": "READY_FOR_DISTRIBUTION"}},
                {"type": "appInfos", "id": "info-next", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION",
                                                                     "state": "PREPARE_FOR_SUBMISSION"}}]}
        if path.endswith("/appInfoLocalizations"):
            return 200, {"data": [{"type": "appInfoLocalizations", "id": f"info-{l}", "attributes": {"locale": l, **a}}
                                  for l, a in self.info.items()]}
        if path.endswith("/appStoreVersionLocalizations"):
            return 200, {"data": [{"type": "appStoreVersionLocalizations", "id": f"text-{l}",
                                   "attributes": {"locale": l, **a}} for l, a in self.text.items()]}
        if path.endswith("/appScreenshotSets"):
            return 200, {"data": [{"type": "appScreenshotSets", "id": "set-duo",
                                   "attributes": {"screenshotDisplayType": "APP_IPHONE_DUO"}}]}
        if path.endswith("/appScreenshots"):
            return 200, {"data": [{"type": "appScreenshots", "id": f"s{n}", "attributes": {"fileName": "x.png"}}
                                  for n in range(4)]}
        if path.endswith("/build"):
            return 200, {"data": None}
        if path.endswith("/appStoreReviewDetail"):
            return 200, {"data": {"type": "appStoreReviewDetails", "id": "r", "attributes": {
                "contactFirstName": "A", "contactLastName": "B", "contactEmail": "a@b.c", "contactPhone": "1",
                "demoAccountRequired": False, "notes": "Notes"}}}
        return 404, {"errors": [{"title": "Not found", "detail": path}]}

    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]


def proposal(**fields):
    return {"version": "1.1.0", "locales": {"en-US": {"whatsNew": "Dishes, leftovers, sauce.", **fields},
                                            "it": {"whatsNew": "Piatti, avanzi, sugo."}}}


class Read(unittest.TestCase):
    def test_an_app_info_in_a_state_it_doesnt_know_is_never_the_editable_one(self):
        stand_in = StandIn()
        answer = stand_in.answer

        def removed_first(path, params):
            status, body = answer(path, params)
            if path.endswith("/appInfos"):
                body["data"][0]["attributes"] = {"appStoreState": "DEVELOPER_REMOVED_FROM_SALE",
                                                 "state": "DEVELOPER_REMOVED_FROM_SALE"}
            return status, body
        stand_in.answer = removed_first
        self.assertEqual(listing.read(stand_in, ACME)["appInfo"]["id"], "info-next")

    def test_reads_the_info_being_prepared_and_the_version(self):
        current = listing.read(StandIn(), ACME)
        self.assertEqual(current["app"]["bundleId"], "com.example.acme")
        self.assertEqual(current["appInfo"]["id"], "info-next")
        self.assertEqual(current["version"], {"id": "version-1", "versionString": "1.1.0",
                                              "state": "PREPARE_FOR_SUBMISSION", "first": False, "build": None})
        self.assertEqual(current["locales"]["it"]["screenshots"], {"APP_IPHONE_DUO": 4})
        self.assertEqual(current["review"], {"contact": True, "demoAccountRequired": False, "notes": True})


class Check(unittest.TestCase):
    def test_limits_are_problems(self):
        problems, _ = listing.check(proposal(name="x" * 31, promotionalText="y" * 171, keywords="z" * 101))
        self.assertIn("en-US: name is 31 characters, the limit is 30", problems)
        self.assertIn("en-US: promotionalText is 171 characters, the limit is 170", problems)
        self.assertIn("en-US: keywords is 101 characters, the limit is 100", problems)

    def test_unknown_fields_and_plain_urls_are_problems(self):
        problems, _ = listing.check(proposal(title="Acme", supportUrl="http://example.com"))
        self.assertIn("en-US: unknown field title", problems)
        self.assertIn("en-US: supportUrl isn't an https:// URL", problems)

    def test_an_update_needs_whats_new(self):
        current = listing.read(StandIn(), ACME)
        problems, _ = listing.check({"version": "1.1.0", "locales": {"it": {"subtitle": "Cucina"}}}, current)
        self.assertIn("it: no What's New (an update needs it)", problems)
        # The app's first version (no other on App Store Connect) asks none, whatever its number.
        first = listing.read(StandIn(version="0.9", first=True), ACME)
        problems, _ = listing.check({"version": "0.9", "locales": {"it": {"subtitle": "Cucina"}}}, first)
        self.assertNotIn("it: no What's New (an update needs it)", problems)

    def test_a_new_locale_needs_a_description_and_keywords(self):
        current = listing.read(StandIn(), ACME)
        new = proposal()
        new["locales"]["de-DE"] = {"name": "Acme", "whatsNew": "Rezepte.", "supportUrl": "https://example.com"}
        problems, _ = listing.check(new, current)
        self.assertIn("de-DE: no description", problems)
        self.assertIn("de-DE: no keywords", problems)

    def test_a_value_that_isnt_text_is_a_problem(self):
        problems, _ = listing.check(proposal(description=5))
        self.assertIn("en-US: description isn't text", problems)

    def test_keyword_waste_is_a_warning(self):
        current = listing.read(StandIn(), ACME)
        problems, warnings = listing.check(proposal(keywords="salad,dessert,salad,plate"), current)
        self.assertEqual(problems, [])
        self.assertIn("en-US: keywords: 'salad' is repeated", warnings)
        self.assertIn("en-US: keywords: 'plate' is already in the name or subtitle", warnings)
        # The same rules as `asco check`: spaces around commas are a problem in both.
        problems, _ = listing.check(proposal(keywords="recipes, dessert"), current)
        self.assertIn("en-US: keywords: no spaces around commas (each one is a character lost)", problems)

    def test_an_empty_keyword_is_a_problem(self):
        problems, _ = listing.check(proposal(keywords="recipes,,dessert"))
        self.assertIn("en-US: keywords: an empty keyword (two commas in a row, or one at an end)", problems)


class Apply(unittest.TestCase):
    def test_a_dry_run_only_reads(self):
        stand_in = StandIn()
        found = listing.apply(stand_in, ACME, proposal(), False, out=lambda _: None)
        self.assertEqual(len(found), 2)
        self.assertEqual(stand_in.writes(), [])

    def test_writes_only_what_changed_where_it_lives(self):
        stand_in = StandIn()
        listing.apply(stand_in, ACME, proposal(subtitle="Plate Recipes & Topping Maker", keywords="recipes,salad"),
                      True, out=lambda _: None)
        writes = [(method, path, body["data"]["attributes"]) for method, path, _, body in stand_in.writes()]
        # The subtitle is the same as before: the app info isn't touched.
        self.assertEqual(writes, [
            ("PATCH", "v1/appStoreVersionLocalizations/text-en-US",
             {"keywords": "recipes,salad", "whatsNew": "Dishes, leftovers, sauce."}),
            ("PATCH", "v1/appStoreVersionLocalizations/text-it", {"whatsNew": "Piatti, avanzi, sugo."})])

    def test_refuses_another_version(self):
        stand_in = StandIn(version="1.2.0")
        with self.assertRaisesRegex(RuntimeError, "proposal is for 1.1.0, App Store Connect is preparing 1.2.0"):
            listing.apply(stand_in, ACME, proposal(), True, out=lambda _: None)
        self.assertEqual(stand_in.writes(), [])

    def test_refuses_a_proposal_over_a_limit_before_writing(self):
        stand_in = StandIn()
        with self.assertRaisesRegex(RuntimeError, "subtitle is 31 characters"):
            listing.apply(stand_in, ACME, proposal(subtitle="s" * 31), True, out=lambda _: None)
        self.assertEqual(stand_in.writes(), [])

    def test_a_new_locale_gets_its_app_info_first(self):
        stand_in = StandIn()
        new = proposal()
        new["locales"]["de-DE"] = {"name": "Acme", "subtitle": "Kochbuch", "description": "Ein Rezeptbuch.",
                                   "keywords": "kochrezepte,dessert", "whatsNew": "Rezepte.", "supportUrl": "https://example.com/support"}
        listing.apply(stand_in, ACME, new, True, out=lambda _: None)
        writes = [(method, path, body) for method, path, _, body in stand_in.writes()]
        # The app info first; App Store Connect then has the version's localization, empty, and it's updated.
        self.assertEqual([(m, p) for m, p, _ in writes if "de-DE" in str(_) or p.endswith("text-de-DE")],
                         [("POST", "v1/appInfoLocalizations"), ("PATCH", "v1/appStoreVersionLocalizations/text-de-DE")])
        post = next(b for m, p, b in writes if m == "POST")
        self.assertEqual(post["data"]["attributes"], {"locale": "de-DE", "name": "Acme", "subtitle": "Kochbuch"})
        self.assertEqual(post["data"]["relationships"], {"appInfo": {"data": {"type": "appInfos", "id": "info-next"}}})
        self.assertEqual(stand_in.text["de-DE"]["keywords"], "kochrezepte,dessert")


class Writes(Home):
    """What the client lets through: reads always, writes only with the key that writes and only to the
    listing's localizations."""

    def connect(self, allow=()):
        self.opener = Opener(lambda request: Answer(200, {"data": {}}))
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.opener,
                           sleep=lambda s: None, allow=allow)

    def test_the_read_key_never_writes(self):
        client = self.connect()
        with self.assertRaises(asc.WriteRefused):
            client.call("PATCH", "v1/appStoreVersionLocalizations/x", body={})
        self.assertEqual(self.opener.requests, [])

    def test_the_write_key_writes_only_localizations(self):
        client = self.connect(asc.LISTING)
        self.assertEqual(client.call("PATCH", "v1/appStoreVersionLocalizations/x", body={"data": {}})[0], 200)
        self.assertEqual(client.call("POST", "v1/appInfoLocalizations", body={"data": {}})[0], 200)
        for method, path in (("PATCH", "v1/appStoreVersions/x"), ("DELETE", "v1/appStoreVersionLocalizations/x"),
                             ("POST", "v1/appStoreVersionSubmissions"), ("PATCH", "v1/apps/1"),
                             ("PATCH", "v1/appInfoLocalizationsEvil/x"),
                             ("POST", "v1/appInfoLocalizations/x/relationships/appInfo")):
            with self.assertRaises(asc.WriteRefused, msg=f"{method} {path}"):
                client.call(method, path, body={})
        self.assertEqual([r["method"] for r in self.opener.requests], ["PATCH", "POST"])
        self.assertEqual(json.loads(self.opener.requests[0]["body"]), {"data": {}})


if __name__ == "__main__":
    unittest.main()
