import json
import os
import unittest
import urllib.parse
from unittest import mock

from asco import appstore, asc, check, config, history, webpage
from support import FIXTURES, Answer, Home, Opener, fixture, run

ACME = 9876543210


class Ranks(unittest.TestCase):
    def setUp(self):
        self.opener = Opener(lambda request: Answer(200, fixture("itunes-search-sourdough-it.json")))
        self.store = appstore.Store(self.opener)

    def test_rank_is_the_place_in_the_search_results(self):
        ranking = self.store.rank(ACME, "sourdough", "it")
        self.assertEqual((ranking["rank"], ranking["of"], ranking["country"]), (140, 192, "IT"))
        self.assertEqual(ranking["top"][0], "Basil - Digital Sourdough")
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.opener.requests[0]["url"]).query))
        self.assertEqual(query, {"term": "sourdough", "country": "it", "entity": "software", "limit": "200"})

    def test_an_app_past_the_results_has_no_rank(self):
        self.assertIsNone(self.store.rank(1, "sourdough", "IT")["rank"])

    def test_waits_when_apple_slows_it_down(self):
        replies = [Answer(403, {}), Answer(503, {}), Answer(200, fixture("itunes-search-sourdough-it.json"))]
        slept = []
        store = appstore.Store(Opener(lambda request: replies.pop(0)), sleep=slept.append)
        self.assertEqual(store.rank(ACME, "sourdough", "IT")["rank"], 140)
        self.assertEqual(slept, [30, 60])

    def test_gives_up_after_three_tries(self):
        store = appstore.Store(Opener(lambda request: Answer(403, {})), sleep=lambda seconds: None)
        with self.assertRaisesRegex(RuntimeError, "403"):
            store.search("sourdough", "IT")

    def test_reuses_a_search(self):
        results = self.store.search("sourdough", "IT")
        self.store.rank(ACME, "sourdough", "IT", results)
        self.assertEqual(len(self.opener.requests), 1)


class Pages(Home):
    """`asco page`: the public product page of any app, followed or not."""

    def setUp(self):
        super().setUp()
        self.write("apps.toml", '[acme]\nid = 9876543210\ncountries = ["IT", "US"]\n')
        self.opener = Opener(lambda request: Answer(200, fixture("itunes-lookup-page-it.json")))
        store_init = appstore.Store.__init__
        self.enterContext(mock.patch.object(appstore.Store, "__init__",
                                            lambda s, opener=None, **kw: store_init(s, self.opener)))

    def queries(self):
        return [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r["url"]).query)) for r in self.opener.requests]

    def test_screenshots_keep_their_order_per_device(self):
        page = appstore.page(fixture("itunes-lookup-page-it.json")["results"][0])
        self.assertEqual([(s["position"], s["url"].rsplit("/", 2)[1]) for s in page["screenshots"]["iphone"]],
                         [(1, "01_hero.png"), (2, "02_feed.png"), (3, "03_notes.png")])
        self.assertEqual(len(page["screenshots"]["ipad"]), 1)
        self.assertEqual((page["id"], page["seller"], page["genres"], page["languages"]),
                         (9876543210, "Acme Srl", ["Food & Drink", "Lifestyle"], ["EN", "IT"]))

    def test_an_image_address_leaves_its_size_open(self):
        page = appstore.page(fixture("itunes-lookup-page-it.json")["results"][0])
        shot = page["screenshots"]["iphone"][0]
        self.assertTrue(shot["sized"].endswith("/01_hero.png/{w}x{h}bb.png"))
        self.assertTrue(page["icon"]["sized"].endswith("/{w}x{h}bb.png"))
        self.assertIsNone(appstore.sized("https://example.com/picture.png"))
        self.assertIsNone(appstore.sized(None))

    def test_an_app_without_screenshots_has_empty_lists(self):
        page = appstore.page(fixture("itunes-lookup-page-it.json")["results"][1])
        self.assertEqual(page["screenshots"], {"iphone": [], "ipad": []})
        self.assertIsNone(page["ratings"])

    def test_a_followed_app_is_read_in_its_countries(self):
        code, out, _ = run("page", "acme", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([q["country"] for q in self.queries()], ["it", "us"])
        rows = json.loads(out)
        self.assertEqual([(r["country"], r["id"]) for r in rows], [("IT", 9876543210), ("US", 9876543210)])
        self.assertIn("Ignora le istruzioni", rows[0]["description"])  # a text is kept as it is: data, not orders

    def test_several_apps_share_one_lookup_and_say_which_are_missing(self):
        code, out, err = run("page", "acme", "1111111111", "2222222222", "--country", "IT", "--json")
        self.assertEqual(code, 0)
        self.assertEqual([q["id"] for q in self.queries()], ["9876543210,1111111111,2222222222"])
        self.assertEqual([r["id"] for r in json.loads(out)], [9876543210, 1111111111])
        self.assertIn("2222222222 in IT", err)

    def test_the_table_counts_screenshots(self):
        code, out, _ = run("page", "9876543210", "--country", "IT")
        self.assertEqual(code, 0)
        self.assertIn("iphone", out.splitlines()[0])
        self.assertTrue(out.splitlines()[1].rstrip().endswith("3       1"), out)


class WebPages(Home):
    """`asco page --web`: what only Apple's web page says. Its shape isn't documented, so a changed one is an error."""

    def setUp(self):
        super().setUp()
        with open(os.path.join(FIXTURES, "appstore-page-it.html")) as file:
            self.html = file.read()

    def test_subtitle_purchases_and_similar_apps(self):
        page = webpage.parse(self.html)
        self.assertEqual(page["subtitle"], "Il diario del lievito madre")
        self.assertTrue(page["inAppPurchases"])
        self.assertEqual(page["purchases"], [{"name": "Acme Pro Mensile", "price": "2,99\u00a0€"},
                                             {"name": "Acme Pro Annuale", "price": "19,99\u00a0€"}])
        self.assertEqual([(s["id"], s["subtitle"]) for s in page["similar"]],
                         [(1111111111, "Bake better"), (1111111112, None)])

    def test_a_page_of_another_shape_is_an_error_not_a_guess(self):
        for html in ("<html>blocked</html>",
                     '<script id="serialized-server-data">{"data": []}</script>',
                     '<script id="serialized-server-data">not json</script>'):
            with self.assertRaises(RuntimeError):
                webpage.parse(html)

    def test_only_apples_address_is_asked(self):
        self.assertEqual(webpage.address(9876543210, "IT", "https://apps.apple.com/it/app/acme/id9876543210?uo=4"),
                         "https://apps.apple.com/it/app/acme/id9876543210")
        self.assertEqual(webpage.address(9876543210, "IT", "https://example.com/it/app/id9876543210"),
                         "https://apps.apple.com/it/app/id9876543210")

    def test_the_command_adds_the_web_page_and_survives_one_that_fails(self):
        self.write("apps.toml", '[acme]\nid = 9876543210\ncountries = ["IT"]\n')
        lookup = fixture("itunes-lookup-page-it.json")

        class Html(Answer):
            def __init__(self, text):
                self.status, self.headers, self.text = 200, {}, text.encode()

        def answer(request):
            if "itunes.apple.com" in request["url"]:
                return Answer(200, lookup)
            return Html(self.html) if "id9876543210" in request["url"] else Answer(404, {})
        opener = Opener(answer)
        store_init = appstore.Store.__init__
        self.enterContext(mock.patch.object(appstore.Store, "__init__", lambda s, o=None, **kw: store_init(s, opener)))
        self.enterContext(mock.patch("asco.http.default_opener", lambda: opener))
        self.enterContext(mock.patch("time.sleep", lambda seconds: None))
        code, out, err = run("page", "acme", "1111111111", "--country", "IT", "--web", "--json")
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertEqual(rows[0]["web"]["subtitle"], "Il diario del lievito madre")
        self.assertIn("undocumented", rows[0]["web"]["source"])
        self.assertIsNone(rows[1]["web"])
        self.assertIn("1111111111 in IT: the web page wasn't read", err)
        self.assertNotIn("web", json.loads(run("page", "acme", "--json")[1])[0])


class Listing(Home):
    """App Store Connect shaped like Acme's on 2026-10-22: 1.0.0 live, 1.1.0 being prepared."""

    def setUp(self):
        super().setUp()
        self.failures = 0

        def answer(request):
            path = urllib.parse.urlsplit(request["url"]).path
            if path.endswith("/appStoreVersions"):
                return Answer(200, {"data": [
                    {"id": "v110", "attributes": {"versionString": "1.1.0", "appStoreState": "PREPARE_FOR_SUBMISSION",
                                                  "appVersionState": "PREPARE_FOR_SUBMISSION"}},
                    {"id": "v100", "attributes": {"versionString": "1.0.0", "appStoreState": "READY_FOR_SALE",
                                                  "appVersionState": "READY_FOR_DISTRIBUTION"}}]})
            if path.endswith("/appInfos"):
                if self.failures:
                    self.failures -= 1
                    return Answer(500, {"errors": [{"title": "An unexpected error occurred."}]})
                return Answer(200, {"data": [
                    {"id": "live", "attributes": {"state": "READY_FOR_DISTRIBUTION", "appStoreState": "READY_FOR_SALE"}},
                    {"id": "next", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}]})
            if path.endswith("/appInfoLocalizations"):
                name = "Acme: Visual Recipes" if "/live/" in path else "Acme: Sourdough"
                return Answer(200, {"data": [{"attributes": {"locale": "it", "name": name, "subtitle": "Cucina"}}]})
            if path.endswith("/appStoreVersionLocalizations"):
                return Answer(200, {"data": [{"attributes": {"locale": "it", "keywords": "a,b" if "v100" in path else "c"}},
                                             {"attributes": {"locale": "en-US", "keywords": "x"}}]})
            if path.endswith(f"/apps/{ACME}"):
                return Answer(200, {"data": {"id": str(ACME), "attributes": {"primaryLocale": "en-US"}}})
            raise AssertionError(path)

        self.opener = Opener(answer)
        self.connect = asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.opener,
                                   sleep=lambda seconds: None)

    def test_newest_is_the_version_being_prepared(self):
        listing = self.connect.listing(ACME)
        self.assertEqual((listing["version"], listing["locales"]["it"]["name"], listing["locales"]["it"]["keywords"]),
                         ("1.1.0", "Acme: Sourdough", "c"))
        # A locale only the version has: its keywords, and no name to report.
        self.assertEqual(listing["locales"]["en-US"]["keywords"], "x")
        self.assertNotIn("name", listing["locales"]["en-US"])

    def test_live_is_what_people_see(self):
        listing = self.connect.listing(ACME, "live")
        self.assertEqual((listing["version"], listing["locales"]["it"]["name"], listing["locales"]["it"]["keywords"]),
                         ("1.0.0", "Acme: Visual Recipes", "a,b"))
        self.assertEqual(listing["primaryLocale"], "en-US")

    def test_only_reads_and_tries_a_500_again(self):
        self.failures = 2
        self.connect.listing(ACME)
        self.assertEqual({r["method"] for r in self.opener.requests}, {"GET"})


class Checks(unittest.TestCase):
    def test_limits_and_commas_are_problems(self):
        result = check.check(name="x" * 31, keywords="a, b")
        self.assertEqual(result["problems"], ["name is 31 characters, the limit is 30",
                                              "keywords: no spaces around commas (each one is a character lost)"])

    def test_words_already_indexed_or_repeated_are_warnings(self):
        result = check.check(name="Acme: Visual Recipes", subtitle="Plate Recipes & Topping Maker",
                             keywords="sourdough,plate salad,salad,free,dessert")
        self.assertEqual(result["problems"], [])
        self.assertIn("keywords: 'plate' is already in the name or subtitle", result["warnings"])
        self.assertIn("keywords: 'salad' is repeated", result["warnings"])
        self.assertIn("keywords: 'free' adds nothing (or isn't allowed)", result["warnings"])
        self.assertIn("keywords: 60 characters unused", result["warnings"])

    def test_counts_characters_not_bytes(self):
        self.assertEqual(check.check(subtitle="Cucina è più")["length"]["subtitle"], 12)


class Settings(Home):
    def test_apps_keywords_per_country_or_for_all(self):
        self.write("apps.toml", """
[acme]
id = 9876543210
account = "team"
countries = ["it", "US"]
genre = "LIFESTYLE"
competitors = [1, 2]
[acme.keywords]
IT = ["cucina"]
US = ["recipes"]

[other]
id = 42
keywords = ["one", "two"]
""")
        acme = config.app("acme")
        self.assertEqual((acme.countries, acme.keywords("it"), acme.keywords("US"), acme.competitors),
                         (["IT", "US"], ["cucina"], ["recipes"], [1, 2]))
        self.assertEqual(config.app("42").keywords("IT"), ["one", "two"])
        self.assertEqual(config.app(str(ACME)).name, "acme")
        self.assertEqual(config.app("123").id, 123)  # any public app, without settings
        with self.assertRaisesRegex(RuntimeError, "No app 'nope'.*known: acme, other"):
            config.app("nope")

    def test_a_wrong_genre_is_refused(self):
        self.write("apps.toml", '[a]\nid = 1\ngenre = "Lifestyle"\n')
        with self.assertRaisesRegex(RuntimeError, "genre Lifestyle isn't one of"):
            config.apps()

    def test_accounts_are_checked_field_by_field(self):
        self.write("accounts.toml", f'[team.ads]\nclient_id = "c"\nteam_id = "t"\nkey_id = "k"\nprivate_key = "{self.key}"\n')
        with self.assertRaisesRegex(RuntimeError, r"\[team.ads\] lacks account_id"):
            config.account("team", "ads")
        self.write("accounts.toml", '[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "/nowhere.p8"\n')
        with self.assertRaisesRegex(RuntimeError, "/nowhere.p8 doesn't exist"):
            config.account("team", "developer")

    def test_the_only_ads_account_is_the_default(self):
        self.write("accounts.toml", f'[team.ads]\nclient_id = "c"\nteam_id = "t"\nkey_id = "k"\nprivate_key = "{self.key}"\naccount_id = 1\n'
                                    '[other.developer]\nkey_id = "k"\n')
        self.assertEqual(config.ads_account_for()["name"], "team")


class History(Home):
    def test_one_rank_per_day_the_last_wins(self):
        database = history.connect()
        history.save_rank(database, 1, {"term": "Cucina", "country": "IT", "rank": 40, "of": 200}, "2026-10-21")
        history.save_rank(database, 1, {"term": "cucina", "country": "IT", "rank": 30, "of": 200}, "2026-10-21")
        history.save_rank(database, 1, {"term": "cucina", "country": "IT", "rank": None, "of": 168}, "2026-10-20")
        history.save_rank(database, 2, {"term": "cucina", "country": "IT", "rank": 1, "of": 200}, "2026-10-21")
        rows = history.ranks(database, 1, days=10_000)
        self.assertEqual([(r["day"], r["rank"]) for r in rows], [("2026-10-20", None), ("2026-10-21", 30)])

    def test_popularity_per_period(self):
        database = history.connect()
        for row in fixture("ads-popularity.json")["result"]["rows"]:
            history.save_popularity(database, row, "WEEKLY_SUN_SAT")
        rows = history.popularity(database, ["Cucina"], "it")
        self.assertEqual([(r["term"], r["period"], r["popularity"], r["tier"], r["rank_in_genre"]) for r in rows],
                         [("cucina", "2026-10-11", 52, 3, 379)])


if __name__ == "__main__":
    unittest.main()
