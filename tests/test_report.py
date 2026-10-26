"""asco/report.py's rules on made-up histories: each action fires above its threshold and stays quiet below."""
import datetime as dt
import unittest

from asco import report


def days_back(n, end="2026-11-14"):
    last = dt.date.fromisoformat(end)
    return [(last - dt.timedelta(days=i)).isoformat() for i in range(n)]


def engagement(days, source, impressions, page_views, get_taps=0, key="source"):
    return [{"day": d, key: source, "impressions": impressions, "page_views": page_views, "get_taps": get_taps} for d in days]


def build(thresholds=None, **over):
    data = {"by_source": [], "by_country": [], "sales": [], "ranks": [], "popularity": [], "ratings": [], "reviews": []}
    data.update(over)
    return report.build(7, **data, thresholds=thresholds)


def kinds(result):
    return [a["kind"] for a in result["actions"]]


class Period(unittest.TestCase):
    def test_ends_at_the_latest_analytics_day_and_compares_with_the_week_before(self):
        result = build(by_source=engagement(days_back(14), "App Store search", 10, 2),
                       ranks=[{"day": "2026-11-16", "term": "x", "country": "IT", "rank": 5, "depth": 200}])
        self.assertEqual(result["period"], {"from": "2026-11-08", "to": "2026-11-14",
                                            "before": ("2026-11-01", "2026-11-07"), "ranksTo": "2026-11-16"})
        self.assertEqual((result["funnel"]["now"]["impressions"], result["funnel"]["before"]["impressions"]), (70, 70))
        self.assertEqual(result["funnel"]["change"]["impressions"], 0)

    def test_an_apps_own_thresholds_replace_the_defaults(self):
        weak_search = engagement(days_back(7), "App Store search", 20, 0)  # 140 impressions, no page view
        self.assertIn("search-first-look", kinds(build(by_source=weak_search)))
        self.assertNotIn("search-first-look", kinds(build(by_source=weak_search, thresholds={"min_impressions": 500})))

    def test_a_change_from_almost_nothing_isnt_a_percentage(self):
        result = build(by_source=engagement(days_back(7), "App Store search", 30, 5)
                       + engagement(["2026-11-01"], "App Store search", 4, 0))
        self.assertIsNone(result["funnel"]["change"]["impressions"])


class Funnel(unittest.TestCase):
    def test_search_first_look_fires_only_with_enough_impressions(self):
        weak = build(by_source=engagement(days_back(7), "App Store search", 20, 0))  # 140 impressions, 0 views
        self.assertIn("search-first-look", kinds(weak))
        few = build(by_source=engagement(days_back(7), "App Store search", 10, 0))  # 70: not judged
        self.assertNotIn("search-first-look", kinds(few))
        self.assertIn("rates are shown but not judged", few["note"])
        good = build(by_source=engagement(days_back(7), "App Store search", 20, 2))  # 10%
        self.assertNotIn("search-first-look", kinds(good))

    def test_page_conversion_counts_pre_orders_and_downloads_not_updates(self):
        views = engagement(days_back(7), "App Store browse", 0, 10)  # 70 page views
        sales = [{"day": "2026-11-10", "kind": "download", "country": "IT", "units": 5},
                 {"day": "2026-11-10", "kind": "update", "country": "IT", "units": 50}]
        self.assertIn("page-conversion", kinds(build(by_source=views, sales=sales)))
        sales.append({"day": "2026-11-11", "kind": "preorder", "country": "IT", "units": 10})
        self.assertNotIn("page-conversion", kinds(build(by_source=views, sales=sales)))  # 15 of 70 = 21%

    def test_view_rate_only_for_search(self):
        result = build(by_source=engagement(days_back(7), "App Store browse", 1, 9) + engagement(days_back(7), "App Store search", 10, 1))
        rates = {s["source"]: s["view_rate"] for s in result["sources"]}
        self.assertEqual(rates, {"App Store search": 0.1, "App Store browse": None})

    def test_a_country_losing_its_impressions(self):
        before = engagement(days_back(7, end="2026-11-07"), "IT", 20, 2, key="country")
        after = engagement(days_back(7), "IT", 10, 1, key="country")
        result = build(by_source=engagement(days_back(14), "App Store search", 1, 0), by_country=before + after)
        drop = next(a for a in result["actions"] if a["kind"] == "country-drop")
        self.assertIn("fell 50% (140 → 70)", drop["text"])


class Search(unittest.TestCase):
    def test_moves_entries_and_popular_terms_the_app_misses(self):
        ranks = [{"day": "2026-11-08", "term": "pasta", "country": "IT", "rank": None, "depth": 200},
                 {"day": "2026-11-14", "term": "pasta", "country": "IT", "rank": 40, "depth": 200},
                 {"day": "2026-11-08", "term": "sourdough", "country": "IT", "rank": 140, "depth": 200},
                 {"day": "2026-11-14", "term": "sourdough", "country": "IT", "rank": 12, "depth": 200},
                 {"day": "2026-11-08", "term": "pane", "country": "IT", "rank": None, "depth": 200},
                 {"day": "2026-11-14", "term": "pane", "country": "IT", "rank": None, "depth": 200}]
        popularity = [{"term": "pane", "country": "IT", "period": "2026-11-01", "popularity": 30},
                      {"term": "pane", "country": "IT", "period": "2026-11-08", "popularity": 69}]
        result = build(by_source=engagement(["2026-11-14"], "App Store search", 1, 0), ranks=ranks, popularity=popularity)
        terms = result["terms"]
        self.assertEqual([t["term"] for t in terms["entered"]], ["pasta"])
        self.assertEqual(terms["moved"], [{"term": "sourdough", "country": "IT", "from": 140, "to": 12, "by": 128}])
        self.assertEqual(terms["absentPopular"], [{"term": "pane", "country": "IT", "popularity": 69}])  # the latest week
        self.assertIn("popular-absent", kinds(result))


class Ratings(unittest.TestCase):
    def test_ask_for_ratings_when_downloads_come_without_them(self):
        sales = [{"day": "2026-11-12", "kind": "download", "country": "IT", "units": 25}]
        ratings = [{"day": "2026-11-14", "country": "IT", "count": 3, "average": 5.0}]
        self.assertIn("few-ratings", kinds(build(by_source=engagement(["2026-11-14"], "x", 0, 0), sales=sales, ratings=ratings)))
        ratings[0]["count"] = 12
        self.assertNotIn("few-ratings", kinds(build(by_source=engagement(["2026-11-14"], "x", 0, 0), sales=sales, ratings=ratings)))
        # Downloads in a country the app doesn't follow: its ratings were never read, so nothing to say.
        sales = [{"day": "2026-11-12", "kind": "download", "country": "DE", "units": 30}]
        self.assertNotIn("few-ratings", kinds(build(by_source=engagement(["2026-11-14"], "x", 0, 0), sales=sales, ratings=ratings)))

    def test_low_reviews_come_first(self):
        reviews = [{"day": "2026-11-13", "country": "IT", "rating": 1, "title": "Crash", "body": "si chiude"},
                   {"day": "2026-11-13", "country": "IT", "rating": 5, "title": "Bella", "body": ""}]
        result = build(by_source=engagement(days_back(7), "App Store search", 20, 0), reviews=reviews)
        self.assertEqual(result["actions"][0]["kind"], "low-reviews")
        self.assertEqual((result["reviews"]["new"], result["reviews"]["average"]), (2, 3.0))

    def test_older_low_reviews_without_an_answer(self):
        reviews = [{"day": "2026-10-20", "country": "IT", "rating": 2, "title": "Lenta", "body": "", "answered": None},
                   {"day": "2026-10-21", "country": "IT", "rating": 1, "title": "Crash", "body": "", "answered": "PUBLISHED"},
                   {"day": "2026-06-01", "country": "IT", "rating": 1, "title": "Vecchia", "body": "", "answered": None}]
        result = build(by_source=engagement(["2026-11-14"], "x", 0, 0), reviews=reviews)
        action = next(a for a in result["actions"] if a["kind"] == "unanswered-low")
        self.assertEqual([r["title"] for r in action["reviews"]], ["Lenta"])  # answered and too old: left out
        self.assertNotIn("low-reviews", kinds(result))  # none new in the period


if __name__ == "__main__":
    unittest.main()
