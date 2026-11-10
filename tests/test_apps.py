"""Setting asco-kit up from nothing with commands: an app, its keywords, its competitors."""
import json
import tomllib
import urllib.parse
import unittest
from unittest import mock

from asco import appstore, apps, config, schedule
from support import Answer, Home, Opener, run

ACME = {"trackId": 9876543210, "trackName": "Acme: Visual Recipes", "primaryGenreName": "Lifestyle"}
BRAMBLE = {"trackId": 1000000001, "trackName": "Bramble: Recipes & Dessert", "primaryGenreName": "Lifestyle"}
PEBBLE = {"trackId": 1000000002, "trackName": "Pebble: Topping Recipes", "primaryGenreName": "Graphics & Design"}
CATALOG = {a["trackId"]: a for a in (ACME, BRAMBLE, PEBBLE)}


class FromNothing(Home):
    def setUp(self):
        super().setUp()

        def lookup(request):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request["url"]).query))
            ids = [int(i) for i in query["id"].split(",")]
            # Acme isn't sold in JP, to check a missing country is refused.
            found = [CATALOG[i] for i in ids if i in CATALOG and not (query["country"] == "jp" and i == 9876543210)]
            return Answer(200, {"resultCount": len(found), "results": found})

        self.store = Opener(lookup)
        init = appstore.Store.__init__
        self.enterContext(mock.patch.object(appstore.Store, "__init__", lambda s, opener=None, **kw: init(s, self.store)))
        self.enterContext(mock.patch.object(schedule, "status", lambda **kw: {"installed": False}))

    def toml(self):
        with open(f"{self.home}/apps.toml", "rb") as file:
            return tomllib.load(file)

    def test_doctor_says_where_to_start(self):
        code, out, _ = run("doctor")
        steps = json.loads(out)["next"]
        self.assertTrue(steps[0].startswith("Apple Ads"))
        self.assertTrue(steps[1].startswith("App Store Connect"))
        self.assertTrue(steps[2].startswith("Follow an app: asco app add"))

    def test_an_app_keywords_and_competitors_by_command(self):
        code, out, err = run("app", "add", "acme", "9876543210", "--country", "it,us")
        self.assertEqual(code, 0, err)
        self.assertIn("Lifestyle → LIFESTYLE", out)
        self.assertEqual(self.toml()["acme"], {"id": 9876543210, "countries": ["IT", "US"], "genre": "LIFESTYLE",
                                                  "competitors": [], "keywords": []})
        self.assertIn("Keywords for acme", " ".join(json.loads(run("doctor")[1])["next"]))

        # Every country, then one country of its own: the list becomes a table per country.
        self.assertEqual(run("keywords", "add", "acme", "Sourdough", "dessert", "sourdough")[0], 0)
        self.assertEqual(run("keywords", "add", "acme", "cucina", "--country", "IT")[0], 0)
        self.assertEqual(self.toml()["acme"]["keywords"], {"IT": ["sourdough", "dessert", "cucina"],
                                                              "US": ["sourdough", "dessert"]})
        self.assertEqual(run("keywords", "remove", "acme", "dessert")[0], 0)
        self.assertEqual(self.toml()["acme"]["keywords"], {"IT": ["sourdough", "cucina"], "US": ["sourdough"]})
        self.assertEqual(config.app("acme").keywords("it"), ["sourdough", "cucina"])

        code, out, err = run("competitors", "add", "acme", "1000000001", "1000000002")
        self.assertEqual(code, 0, err)
        self.assertIn("+ Bramble: Recipes & Dessert (1000000001)", out)
        self.assertEqual(self.toml()["acme"]["competitors"], [1000000001, 1000000002])
        self.assertEqual(run("competitors", "remove", "acme", "1000000002")[0], 0)
        self.assertEqual(config.app("acme").competitors, [1000000001])

        code, out, _ = run("app", "list", "--json")
        self.assertEqual(json.loads(out), [{"name": "acme", "id": 9876543210, "account": None, "countries": "IT,US",
                                            "keywords": 3, "competitors": 1, "dashboard": ""}])
        self.assertEqual(run("app", "remove", "acme")[0], 0)
        self.assertEqual(self.toml(), {})

    def test_what_is_refused(self):
        self.assertIn("isn't on the App Store in JP", run("app", "add", "acme", "9876543210", "--country", "IT,JP")[2])
        self.assertIn("lowercase letters", run("app", "add", "Acme App", "9876543210")[2])
        self.assertIn("isn't an App Store ID", run("app", "add", "acme", "id9876543210")[2])
        # A category without a clear Apple Ads genre needs one named.
        self.assertIn("pass --genre", run("app", "add", "pebble", "1000000002")[2])
        self.assertEqual(run("app", "add", "pebble", "1000000002", "--genre", "PHOTO_VIDEO")[0], 0)
        self.assertIn("already in apps.toml", run("app", "add", "pebble", "1000000002", "--genre", "PHOTO_VIDEO")[2])
        self.assertIn("under another name", run("app", "add", "pebble2", "1000000002", "--genre", "PHOTO_VIDEO")[2])
        self.assertIn("Not on the App Store in US: 1", run("competitors", "add", "pebble", "1")[2])
        self.assertIn("isn't followed in IT", run("keywords", "add", "pebble", "x", "--country", "IT")[2])
        self.assertIn("No account 'nope'", run("app", "add", "acme", "9876543210", "--account", "nope")[2])

    def test_an_app_not_out_yet_is_followed_without_the_app_store(self):
        self.assertIn("--unreleased", run("app", "add", "soon", "1000009999")[2])
        code, out, err = run("app", "add", "soon", "1000009999", "--unreleased", "--country", "IT")
        self.assertEqual(code, 0, err)
        self.assertIn("not on the App Store yet", out)
        self.assertEqual(self.toml()["soon"], {"id": 1000009999, "countries": ["IT"], "competitors": [], "keywords": []})

    def test_force_updates_an_app_and_keeps_what_it_follows(self):
        run("app", "add", "acme", "9876543210", "--country", "IT", "--dashboard", "https://claude.ai/artifact/x")
        run("keywords", "add", "acme", "cucina")
        run("competitors", "add", "acme", "1000000001")
        code, _, err = run("app", "add", "acme", "9876543210", "--force", "--country", "IT,US")
        self.assertEqual(code, 0, err)
        entry = self.toml()["acme"]
        self.assertEqual((entry["countries"], entry["keywords"], entry["competitors"], entry["dashboard"]),
                         (["IT", "US"], ["cucina"], [1000000001], "https://claude.ai/artifact/x"))

    def test_old_commands_still_show_data(self):
        run("app", "add", "acme", "9876543210")
        code, out, err = run("app", "acme", "--json")
        self.assertEqual((code, json.loads(out)[0]["trackName"]), (0, "Acme: Visual Recipes"))
        code, out, err = run("competitors", "acme", "1000000001", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual({r["trackId"] for r in json.loads(out)}, {9876543210, 1000000001})


class Writing(Home):
    def test_a_hand_written_file_reads_back_the_same(self):
        self.write("apps.toml", """
[acme]
id = 9876543210
account = "personal"
countries = ["IT", "US"]
genre = "LIFESTYLE"
competitors = [1000000001, 1000000003]
dashboard = "https://claude.ai/artifact/x"

[acme.keywords]
IT = ["sourdough", "batchcooking", "cucina", "ricette veloci", "slow cooking", "forno", "dessert", "salsine",
      "topping", "aperitif", "cucinare", "pane", "dispensa", "assaggi", "bake", "pasta", "piatti", "risotto"]
US = ["sourdough", "recipes \\"quoted\\""]

[acme.report]
min_impressions = 500
low_page_conversion = 0.1

[other]
id = 1
keywords = ["one"]
""")
        before = apps.load()
        apps.save(before, {1000000001: "Bramble", 1000000003: "Inkwell"})
        self.assertEqual(apps.load(), before)
        with open(f"{self.home}/apps.toml") as file:
            text = file.read()
        self.assertIn("competitors = [1000000001, 1000000003]  # Bramble, Inkwell", text)
        self.assertTrue(all(len(line) <= 112 for line in text.splitlines()), text)
        self.assertEqual(config.app("acme").report, {"min_impressions": 500, "low_page_conversion": 0.1})

    def test_a_threshold_aso_report_doesnt_have_is_refused(self):
        self.write("apps.toml", '[acme]\nid = 1\n\n[acme.report]\nmin_impresions = 500\n')
        with self.assertRaisesRegex(RuntimeError, "min_impresions"):
            config.app("acme")


if __name__ == "__main__":
    unittest.main()
