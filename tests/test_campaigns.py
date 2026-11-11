import datetime as dt
import json
import unittest
from unittest import mock

from asco import ads, campaigns, history
from support import Answer, Home, Opener, fixture, run

APP = 9876543210
RIVAL = 1234567891


def apple(request):
    """Apple Ads by endpoint, from the fixtures: a token for sign-ins, popularity, the rest per path."""
    if "appleid" in request["url"]:
        return Answer(200, {"access_token": "t", "expires_in": 3600})
    path = request["url"].removeprefix(ads.API)
    if path == "insights/apps/search-term-popularity/query":
        return Answer(200, fixture("ads-popularity.json"))
    answers = fixture("ads-campaigns.json")
    return Answer(200, answers[path]) if path in answers else Answer(404, {"error": {"message": path}})


class Shapes(unittest.TestCase):
    def test_rates_come_from_sums_so_totals_add_up(self):
        total = campaigns.total([{"impressions": 1000, "taps": 50, "installs": 10, "spend": 40.0, "currency": "EUR"},
                                 {"impressions": 3000, "taps": 50, "installs": 0, "spend": 10.0}])
        self.assertEqual((total["spend"], total["ttr"], total["cpt"], total["cpi"], total["installRate"]),
                         (50.0, 0.025, 0.5, 5.0, 0.1))
        self.assertEqual(total["currency"], "EUR")

    def test_missing_counts_stay_unknown(self):
        row = campaigns.rates(campaigns.metrics({"localSpend": {"amount": "3.00", "currency": "EUR"}}))
        self.assertEqual((row["impressions"], row["taps"], row["cpt"], row["spend"]), (None, None, None, 3.0))

    def test_period_is_full_days_before_today(self):
        self.assertEqual(campaigns.period(7, dt.date(2026, 11, 11)), (dt.date(2026, 11, 4), dt.date(2026, 11, 10)))

    def test_verdicts(self):
        base = {"term": "x", "spend": 10.0, "taps": 30, "installs": 5, "covered": True, "tracked": True}
        self.assertIn("lower bid", campaigns.verdict({**base, "organic": 2}))
        self.assertIn("add them", campaigns.verdict({**base, "organic": None, "covered": False}))
        self.assertIn("first results", campaigns.verdict({**base, "organic": 40}))
        self.assertIn("asco keywords add", campaigns.verdict({**base, "organic": None, "tracked": False}))
        self.assertIn("taps without installs", campaigns.verdict({**base, "installs": 0, "organic": 30}))
        self.assertIsNone(campaigns.verdict({**base, "organic": 6}))


class Commands(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {APP}\naccount = "team"\ncountries = ["IT"]\n'
                                f'competitors = [{RIVAL}]\nkeywords = ["sourdough", "cucina"]\n')
        self.write("accounts.toml", f'[team.ads]\nclient_id = "c"\nteam_id = "t"\nkey_id = "k"\n'
                                    f'private_key = "{self.key}"\naccount_id = 1\n')
        self.ads = Opener(apple)
        ads_init = ads.Ads.__init__
        self.enterContext(mock.patch.object(ads.Ads, "__init__",
                                            lambda s, account, **kw: ads_init(s, account, opener=self.ads)))
        database = history.connect()
        today = dt.date.today().isoformat()
        history.save_listing(database, APP, "it", {"name": "Acme", "subtitle": "Pane e lievito madre",
                                                   "keywords": "pizza,impasto"}, day=today)
        for app_id, term, rank in ((APP, "sourdough", 2), (APP, "cucina", None), (RIVAL, "cucina", 4),
                                   (RIVAL, "sourdough", 1)):
            history.save_rank(database, app_id, {"term": term, "country": "IT", "rank": rank, "of": 200}, day=today)
        history.save_listing(database, RIVAL, "store:IT", {"name": "Rival Bread"}, day=today)
        database.commit()

    def sent(self, path):
        return [json.loads(r["body"]) for r in self.ads.requests if r["url"] == ads.API + path]

    def test_keywords_join_ideas_popularity_organic_place_and_prices(self):
        code, out, err = run("--json", "ads", "keywords", "acme")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["seeds"], ["cucina", "sourdough"])
        rows = {r["term"]: r for r in data["keywords"]}
        self.assertEqual(list(rows), ["sourdough", "bread recipes", "lievito madre"])  # by suggestion, deduplicated
        self.assertEqual((rows["sourdough"]["organic"], rows["sourdough"]["tracked"], rows["sourdough"]["bid"],
                          rows["sourdough"]["suggestedBid"], rows["sourdough"]["cpt"]), (2, True, 0.9, 1.2, 0.9))
        self.assertTrue(rows["lievito madre"]["inListing"])
        self.assertFalse(rows["bread recipes"]["inListing"])
        self.assertEqual(data["targetCPA"], [{"country": "IT", "amount": 1.85, "currency": "EUR",
                                              "category": "FOOD_AND_DRINK"}])
        ideas = self.sent("suggestions/keywords/query")[0]
        self.assertEqual(ideas["filters"], [
            {"field": "promotedObjectId", "operator": "EQUALS", "value": [str(APP)]},
            {"field": "promotedObjectType", "operator": "EQUALS", "value": ["APPSTORE_APP"]},
            {"field": "terms", "operator": "IN", "value": ["cucina", "sourdough"]},
            {"field": "countriesOrRegions", "operator": "IN", "value": ["IT"]}])
        self.assertEqual(self.sent("suggestions/target-cpas/query")[0]["filters"][-1],
                         {"field": "countryOrRegion", "operator": "IN", "value": ["IT"]})

    def test_campaigns_keep_the_apps_own_with_their_numbers(self):
        code, out, err = run("--json", "ads", "campaigns", "acme", "--days", "7")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        [campaign] = data["campaigns"]
        self.assertEqual((campaign["name"], campaign["budget"], campaign["strategy"], campaign["bid"],
                          campaign["countries"], campaign["spend"], campaign["installs"], campaign["cpi"]),
                         ("Acme IT search", 20.0, "MANUAL_CPC", 0.9, ["IT"], 180.0, 40, 4.5))
        self.assertEqual(campaign["reasons"], ["BUDGET_LIMITED"])
        self.assertEqual(data["total"]["spend"], 180.0)  # the other app's campaign isn't counted
        body = self.sent("reports/apps/campaigns/query")[0]
        start, end = campaigns.period(7)
        self.assertEqual(body["timeRange"], {"start": start.isoformat(), "end": end.isoformat(), "timeZone": "ORTZ"})
        query = self.sent("campaigns/query")[0]
        self.assertIn({"field": "promotedObjectId", "operator": "EQUALS", "value": str(APP)}, query["filters"])

    def test_report_by_terms_keeps_hidden_terms_in_the_total_only(self):
        code, out, err = run("ads", "report", "acme", "--by", "terms")
        self.assertEqual(code, 0, err)
        self.assertIn("pane fatto in casa", out)
        self.assertIn("terms Apple hides (fewer than 10 impressions each): 28.00 of the spend, 7 installs", out)
        self.assertIn("total: 180.00 EUR", out)
        body = self.sent("reports/apps/searchterms/query")[0]
        self.assertEqual(body["filters"], [{"field": "campaignId", "operator": "EQUALS", "value": 111}])
        self.assertNotIn("options", body)  # search-term reports refuse EMPTY_METRICS

    def test_report_names_a_campaign_or_says_there_is_none(self):
        self.assertEqual(run("ads", "report", "acme", "--campaign", "IT search")[0], 0)
        code, _, err = run("ads", "report", "acme", "--campaign", "nope")
        self.assertEqual(code, 2)
        self.assertIn("No campaign of acme is 'nope'", err)

    def test_overlap_holds_paid_terms_against_organic_places_and_the_listing(self):
        code, out, err = run("--json", "ads", "overlap", "acme")
        self.assertEqual(code, 0, err)
        rows = {r["term"]: r for r in json.loads(out)["terms"]}
        self.assertNotIn(campaigns.SUPPRESSED, rows)
        self.assertIn("lower bid", rows["sourdough"]["verdict"])        # organic #2 already
        self.assertIn("converts in ads", rows["lievito madre"]["verdict"])  # in the subtitle, but not tracked
        self.assertIn("taps without installs", rows["pane fatto in casa"]["verdict"])
        self.assertEqual(self.sent("reports/apps/searchterms/query")[0]["groupBy"], ["countryOrRegion"])

    def test_share_shows_the_last_week(self):
        code, out, err = run("ads", "share", "acme")
        self.assertEqual(code, 0, err)
        self.assertIn("week of 2026-11-01", out)
        self.assertIn("50%–60%", out)
        self.assertNotIn("2026-10-25", out)
        body = self.sent("insights/apps/impression-share/query")[0]
        self.assertEqual(body["timeRange"]["granularity"], "WEEKLY_SUN_SAT")

    def test_ads_never_writes(self):
        client = ads.Ads(self.ads_account())
        with self.assertRaises(ads.WriteRefused):
            client.request("PUT", "campaigns/111", {"status": "PAUSED"})

    def test_gap_from_the_history(self):
        code, out, err = run("--json", "gap", "acme")
        self.assertEqual(code, 0, err)
        rows = {r["term"]: r for r in json.loads(out)}
        self.assertTrue(rows["cucina"]["gap"])
        self.assertEqual((rows["cucina"]["best"], rows["cucina"]["competitor"]), (4, "Rival Bread"))
        self.assertFalse(rows["sourdough"]["gap"])
        self.assertEqual(rows["sourdough"]["ahead"], 1)


if __name__ == "__main__":
    unittest.main()
