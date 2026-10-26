import json
import os
import shutil
import unittest
from unittest import mock

from asco import ads, appstore, history
from support import Answer, Home, Opener, fixture, run


class Track(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", '[acme]\nid = 9876543210\naccount = "team"\ncountries = ["IT"]\n'
                                'keywords = ["sourdough", "cucina"]\n')
        self.write("accounts.toml", f'[team.ads]\nclient_id = "c"\nteam_id = "t"\nkey_id = "k"\n'
                                    f'private_key = "{self.key}"\naccount_id = 1\n')
        search = fixture("itunes-search-sourdough-it.json")
        self.store = Opener(lambda request: Answer(200, search))
        popularity = fixture("ads-popularity.json")
        self.ads = Opener(lambda request: Answer(200, {"access_token": "t", "expires_in": 3600})
                          if "appleid" in request["url"] else Answer(200, popularity))
        store_init, ads_init = appstore.Store.__init__, ads.Ads.__init__
        self.enterContext(mock.patch.object(appstore.Store, "__init__",
                                            lambda s, opener=None, **kw: store_init(s, self.store)))
        self.enterContext(mock.patch.object(ads.Ads, "__init__",
                                            lambda s, account, **kw: ads_init(s, account, opener=self.ads)))
        # The autocomplete `track` asks for terms Apple doesn't list: never the network here.
        self.suggested = []
        self.enterContext(mock.patch("asco.hints.suggestions",
                                     lambda prefix, country, opener=None: self.suggested.append(prefix) or []))

    def test_one_apps_failure_leaves_the_others_tracked(self):
        self.write("apps.toml", '[broken]\nid = 1\ncountries = ["IT"]\nkeywords = ["gone"]\n\n'
                                '[acme]\nid = 9876543210\naccount = "team"\ncountries = ["IT"]\nkeywords = ["sourdough"]\n')
        search = fixture("itunes-search-sourdough-it.json")
        self.store.answer = lambda request: (Answer(404, {"error": "gone"}) if "term=gone" in request["url"]
                                             else Answer(200, search))
        code, out, _ = run("--json", "track", "--all", "--no-popularity")
        self.assertEqual(code, 1)
        broken, acme = json.loads(out)
        self.assertIn("404", broken["error"])
        self.assertEqual([(r["term"], r["rank"]) for r in acme["ranks"]], [("sourdough", 140)])

    def test_track_writes_ranks_and_popularity_then_history_reads_them(self):
        code, out, err = run("--json", "track", "acme")
        self.assertEqual(code, 0, err)
        report = json.loads(out)[0]
        self.assertEqual([(r["term"], r["rank"]) for r in report["ranks"]], [("sourdough", 140), ("cucina", 140)])
        self.assertEqual(report["popularity"], {"rows": 2})
        body = self.ads.json_bodies()[0]
        self.assertIn({"field": "searchTerm", "operator": "IN", "value": ["cucina", "sourdough"]}, body["filters"])

        code, out, _ = run("history", "acme", "--json")
        data = json.loads(out)
        self.assertEqual(sorted((r["term"], r["rank"]) for r in data["ranks"]), [("cucina", 140), ("sourdough", 140)])
        self.assertEqual([(r["term"], r["popularity"]) for r in data["popularity"]], [("cucina", 52)])

    def test_track_records_competitors_from_the_same_searches_and_export_has_them(self):
        self.write("apps.toml", '[acme]\nid = 9876543210\naccount = "team"\ncountries = ["IT"]\n'
                                'keywords = ["sourdough"]\ncompetitors = [1000100000, 1]\n')
        self.assertEqual(run("track", "acme", "--no-popularity")[0], 0)
        searches = [r for r in self.store.requests if "/search" in r["url"]]
        self.assertEqual(len(searches), 1)  # one search serves the app and its competitors
        code, out, err = run("export", "acme", "--offline")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(sorted((r["appId"], r["rank"]) for r in data["ranks"]),
                         [(1, None), (1000100000, 1), (9876543210, 140)])
        self.assertEqual(data["app"]["keywords"], {"IT": ["sourdough"]})
        self.assertEqual([c["id"] for c in data["competitors"]], [1000100000, 1])
        code, _, err = run("export", "acme", "--offline", "--rows", f"{self.home}/rows")
        self.assertEqual(code, 0, err)
        with open(f"{self.home}/rows/ranks.json") as file:
            rows = json.load(file)
        self.assertEqual(sorted((r["app"], r["self"], r["rank"]) for r in rows),
                         [("1", False, None), ("1000100000", False, 1), ("acme", True, 140)])
        self.assertEqual(set(rows[0]), {"app", "appId", "self", "term", "country", "day", "rank", "depth"})
        with open(f"{self.home}/rows/visibility.json") as file:
            [visibility] = json.load(file)
        # Acme is 140th for its one term, which Apple doesn't list: weight 1/√140 of a possible 1.
        self.assertEqual((visibility["country"], visibility["terms"]), ("IT", 1))
        self.assertAlmostEqual(visibility["score"], 100 / 140 ** 0.5, places=1)
        with open(f"{self.home}/rows/changes.json") as file:
            changes = json.load(file)
        # The first snapshots start each listing's history: listed as starts, never as changes, so the file
        # always has rows for a dashboard to load.
        self.assertTrue(changes)
        self.assertEqual({c["kind"] for c in changes}, {"start"})
        # App 1 isn't on the store, so it has no listing to start from.
        self.assertEqual({c["app"] for c in changes}, {"acme", "1000100000"})
        # No sales or Analytics yet: those files aren't written (a dashboard can't load an empty one), and a
        # stale one from an earlier export goes.
        self.write("rows/sales.json", "[]")
        run("export", "acme", "--offline", "--rows", f"{self.home}/rows")
        for name in ("sales", "engagement", "sources"):
            self.assertFalse(os.path.exists(f"{self.home}/rows/{name}.json"), name)
        from asco import history
        database = history.connect()
        history.save_sales(database, 9876543210, [{"day": "2026-10-20", "kind": "preorder", "country": "IT",
                                                   "device": "iPhone", "units": 3, "cancelled": 0}], ["2026-10-20"])
        database.commit()
        run("export", "acme", "--offline", "--rows", f"{self.home}/rows")
        with open(f"{self.home}/rows/sales.json") as file:
            self.assertEqual(json.load(file)[0]["units"], 3)

    def test_backfill_asks_for_a_year_in_one_request_and_keeps_every_week(self):
        week = lambda day, term, score: {"searchTerm": term, "countryOrRegion": "IT", "genre": "LIFESTYLE",
                                         "week": day, "searchPopularity1to100": score, "searchPopularity1to5": 3,
                                         "rankInGenre": 10, "searchPopularityInGenre": 50}
        answer = {"result": {"rows": [week("2025-10-12", "cucina", 58), week("2026-04-12", "cucina", 51),
                                      week("2026-10-11", "cucina", 52)]}}
        self.ads.answer = lambda request: (Answer(200, {"access_token": "t", "expires_in": 3600})
                                           if "appleid" in request["url"] else Answer(200, answer))
        code, out, err = run("backfill", "acme")
        self.assertEqual(code, 0, err)
        report = json.loads(out)[0]
        self.assertEqual((report["rows"], report["from"], report["to"], report["neverListed"]),
                         (3, "2025-10-12", "2026-10-11", ["sourdough (IT)"]))
        body = self.ads.json_bodies()[0]
        start, end = ads.last_week()
        self.assertEqual(body["timeRange"]["end"], end.isoformat())
        self.assertEqual(body["timeRange"]["start"], (start - __import__("datetime").timedelta(weeks=52)).isoformat())
        rows = history.popularity(history.connect(), ["cucina"], "IT")
        self.assertEqual([(r["period"], r["popularity"]) for r in rows],
                         [("2025-10-12", 58), ("2026-04-12", 51), ("2026-10-11", 52)])

    def test_track_keeps_ranks_when_apple_ads_fails(self):
        self.ads.answer = lambda request: Answer(401, {"error": "invalid_client"})
        code, out, _ = run("--json", "track", "acme")
        self.assertEqual(code, 0)
        report = json.loads(out)[0]
        self.assertIn("sign-in failed (401)", report["popularity"]["error"])
        self.assertEqual(len(history.ranks(history.connect(), 9876543210, days=1)), 2)

    def test_popularity_says_which_terms_apple_doesnt_list(self):
        code, out, err = run("popularity", "--app", "acme", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["notListed"], ["sourdough"])

    def test_errors_are_one_line_and_exit_2(self):
        code, _, err = run("rank", "nope")
        self.assertEqual((code, err.strip()), (2, f"asco: No app 'nope' in {self.home}/apps.toml (known: acme)"))

    def test_the_key_that_writes_is_sealed_behind_touch_id(self):
        from asco import config, keys
        imported = []
        self.enterContext(mock.patch.object(keys, "import_touchid", lambda name, path: imported.append(name)))
        self.enterContext(mock.patch.object(keys, "import_p8", lambda *a, **kw: self.fail("not the keychain")))
        shutil.copy(self.key, f"{self.home}/AuthKey_W.p8")  # a real key: setup-asc checks it before anything
        code, out, err = run("setup-asc", "team", "--role", "app-manager", "--key-id", "W", "--issuer-id", "I", "--p8", f"{self.home}/AuthKey_W.p8")
        self.assertEqual(code, 0, err)
        self.assertEqual(imported, ["team-app-manager"])
        self.assertIn("every use asks for Touch ID", out)
        self.assertEqual(config.account("team", "app_manager")["key"], "touchid:team-app-manager")
        # A dry run never needs it; --apply without it says how to add one.
        self.write("apps.toml", '[acme]\nid = 9876543210\naccount = "other"\n')
        self.write("proposal.json", '{"version": "1.1.0", "locales": {}}')
        self.write("accounts.toml", '[other.developer]\nkey_id = "k"\nissuer_id = "i"\nkey = "keychain:x"\n')
        code, _, err = run("listing", "apply", "acme", f"{self.home}/proposal.json", "--apply")
        self.assertIn("other has no App Manager key: asco setup-asc other --role app-manager", err)

    def test_the_reports_key_reads_without_asking_and_keeps_the_vendor_number(self):
        from asco import config, keys
        imported = []
        self.enterContext(mock.patch.object(keys, "import_p8", lambda name, path: imported.append(name)))
        shutil.copy(self.key, f"{self.home}/AuthKey_R.p8")  # a real key: setup-asc checks it before anything
        p8 = f"{self.home}/AuthKey_R.p8"
        self.assertIn("needs --vendor-number", run("setup-asc", "team", "--role", "sales-and-reports", "--key-id", "R",
                                                   "--issuer-id", "I", "--p8", p8)[2])
        code, _, err = run("setup-asc", "team", "--role", "sales-and-reports", "--vendor-number", "12345678", "--key-id", "R",
                           "--issuer-id", "I", "--p8", p8)
        self.assertEqual(code, 0, err)
        self.assertEqual(imported, ["team-sales-and-reports"])
        account = config.account("team", "sales_and_reports")
        self.assertEqual((account["key"], account["vendor_number"]), ("keychain:team-sales-and-reports", "12345678"))

    def test_setup_asc_checks_the_file_before_replacing_a_key(self):
        from asco import keys
        removed = []
        self.enterContext(mock.patch.object(keys, "remove", removed.append))
        self.write("bad.p8", "not a key")
        code, _, err = run("setup-asc", "team", "--force", "--key-id", "K", "--issuer-id", "I", "--p8", f"{self.home}/bad.p8")
        self.assertIn("isn't a private key", err)
        self.assertEqual(removed, [])

    def test_setup_asc_imports_the_key_and_writes_only_a_reference(self):
        from asco import config, keys
        imported, deleted = [], []
        self.enterContext(mock.patch.object(keys, "import_p8", lambda name, path: imported.append((name, path))))
        self.enterContext(mock.patch.object(keys, "signer", lambda *a, **kw: deleted.append(a)))
        p8 = f"{self.home}/AuthKey_K1.p8"
        shutil.copy(self.key, f"{self.home}/AuthKey_K1.p8")  # a real key: setup-asc checks it before anything
        code, out, err = run("setup-asc", "team", "--key-id", "K1", "--issuer-id", "I1", "--p8", p8)
        self.assertEqual(code, 0, err)
        self.assertEqual(imported, [("team-developer", p8)])
        self.assertNotIn("I1", out)
        self.assertIn("still on disk", out)
        with open(f"{self.home}/accounts.toml") as file:
            written = file.read()
        self.assertIn('key = "keychain:team-developer"', written)
        self.assertNotIn("AuthKey", written)
        self.assertEqual(config.account("team", "developer")["issuer_id"], "I1")
        self.assertEqual(config.account("team", "ads")["account_id"], 1)  # the other section stays
        # A second import is refused unless --force, which deletes the old key first.
        self.assertEqual(run("setup-asc", "team", "--key-id", "K2", "--issuer-id", "I2", "--p8", p8)[0], 2)
        code, out, err = run("setup-asc", "team", "--key-id", "K2", "--issuer-id", "I2", "--p8", p8, "--force",
                             "--delete-p8")
        self.assertEqual(code, 0, err)
        self.assertEqual(deleted, [("kc-delete", "team-developer")])
        self.assertEqual(config.account("team", "developer")["key_id"], "K2")
        self.assertFalse(os.path.exists(p8))

    def test_check_fails_on_problems(self):
        self.assertEqual(run("check", "--keywords", "a, b")[0], 1)
        self.assertEqual(run("check", "--keywords", "a,b")[0], 0)


if __name__ == "__main__":
    unittest.main()
