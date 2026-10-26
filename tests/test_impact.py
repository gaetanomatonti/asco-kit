import datetime as dt
import unittest

from asco import check, history, impact
from support import Home

ACME = 9876543210


def day(offset, start="2026-11-01"):
    return (dt.date.fromisoformat(start) + dt.timedelta(days=offset)).isoformat()


class Snapshots(Home):
    def test_a_listing_is_kept_only_when_it_changes(self):
        database = history.connect()
        v1 = {"name": "Acme: Visual Recipes", "subtitle": "Cucina", "keywords": "sourdough,dessert", "version": "1.0.0"}
        self.assertTrue(history.save_listing(database, ACME, "it", v1, "2026-10-22"))
        self.assertFalse(history.save_listing(database, ACME, "it", v1, "2026-10-23"))
        self.assertFalse(history.save_listing(database, ACME, "it", v1, "2026-10-24"))
        v2 = {**v1, "keywords": "sourdough,pasta", "version": "1.1.0"}
        self.assertTrue(history.save_listing(database, ACME, "it", v2, "2026-10-25"))
        # Another scope is its own history.
        self.assertTrue(history.save_listing(database, ACME, "store:IT", {"name": "Acme", "version": "1.0.0"}, "2026-10-22"))
        rows = history.listings(database, ACME, "it")
        self.assertEqual([(r["first_seen"], r["last_seen"], r["keywords"]) for r in rows],
                         [("2026-10-22", "2026-10-24", "sourdough,dessert"), ("2026-10-25", "2026-10-25", "sourdough,pasta")])

    def test_a_locale_removed_on_app_store_connect_isnt_filled_any_more(self):
        database = history.connect()
        for day in ("2026-10-22", "2026-10-23"):
            history.save_listing(database, ACME, "it", {"name": "Acme"}, day)
        history.save_listing(database, ACME, "de-DE", {"name": "Acme"}, "2026-10-22")
        history.save_listing(database, ACME, "store:IT", {"name": "Acme"}, "2026-10-23")
        self.assertEqual(sorted(history.filled(database, ACME)), ["it"])

    def test_changes_say_what_moved_and_skip_where_history_starts(self):
        database = history.connect()
        history.save_listing(database, ACME, "it", {"name": "Acme: Visual Recipes", "subtitle": "Cucina con pane",
                                                       "keywords": "sourdough,dessert,salsine", "version": "1.0.0"}, "2026-10-22")
        history.save_listing(database, ACME, "it", {"name": "Acme: Visual Recipes", "subtitle": "Cucina con pane",
                                                       "keywords": "sourdough,pasta,salsine", "version": "1.1.0"}, "2026-11-08")
        history.save_listing(database, ACME, "en-US", {"name": "Acme", "version": "1.0.0"}, "2026-10-22")
        found = impact.changes(history.listings(database, ACME))
        self.assertEqual(len(found), 1)
        change = found[0]
        self.assertEqual((change["scope"], change["day"], change["lastSeenBefore"]), ("it", "2026-11-08", "2026-10-22"))
        self.assertEqual(change["fields"], {"keywords": {"before": "sourdough,dessert,salsine", "after": "sourdough,pasta,salsine"},
                                            "version": {"before": "1.0.0", "after": "1.1.0"}})
        self.assertEqual((change["added"], change["removed"]), (["pasta"], ["dessert"]))


class Score(unittest.TestCase):
    def test_score_weighs_places_by_demand(self):
        ranks = [{"term": "cucina", "country": "IT", "day": "2026-10-22", "rank": 1},
                 {"term": "pasta", "country": "IT", "day": "2026-10-22", "rank": 4},
                 {"term": "pane", "country": "IT", "day": "2026-10-22", "rank": None}]
        popularity = [{"term": "cucina", "country": "IT", "period": "2026-10-11", "popularity": 50},
                      {"term": "cucina", "country": "IT", "period": "2026-10-18", "popularity": 60},  # starts after: ignored... no, before the 22nd
                      {"term": "pane", "country": "IT", "period": "2026-10-11", "popularity": 40},
                      {"term": "cucina", "country": "IT", "period": "2026-10-25", "popularity": 99}]  # not begun yet
        # cucina 60 × 1, pasta unlisted 1 × .5, pane 40 × 0 → 60.5 of 101.
        [score] = impact.scores(ranks, popularity)
        self.assertEqual((score["country"], score["day"], score["terms"]), ("IT", "2026-10-22", 3))
        self.assertEqual(score["score"], round(100 * 60.5 / 101, 2))

    def test_weights(self):
        self.assertEqual([round(impact.weight(r), 2) for r in (1, 4, 100, None)], [1.0, 0.5, 0.1, 0.0])


class Impact(unittest.TestCase):
    def history(self, days_after):
        """Two terms over 14 days before a change on Nov 15 and `days_after` days from it: "pasta" goes from
        100th to 25th, "cucina" stays 10th."""
        change_day = 14
        ranks = []
        for offset in range(change_day + days_after):
            ranks.append({"term": "pasta", "country": "IT", "day": day(offset), "rank": 100 if offset < change_day else 25})
            ranks.append({"term": "cucina", "country": "IT", "day": day(offset), "rank": 10})
        popularity = [{"term": "pasta", "country": "IT", "period": "2026-10-25", "popularity": 30},
                      {"term": "cucina", "country": "IT", "period": "2026-10-25", "popularity": 50}]
        change = {"appId": ACME, "scope": "it", "country": "IT", "day": day(change_day), "fields": {}, "added": ["pasta"], "removed": []}
        return impact.impact(change, ranks, popularity), ranks, popularity

    def test_before_and_after_with_enough_days(self):
        result, ranks, popularity = self.history(days_after=14)
        week, fortnight = result["windows"]
        self.assertEqual((week["days"], week["daysBefore"], week["daysAfter"], week["enough"]), (7, 7, 7, True))
        self.assertTrue(fortnight["enough"])
        before = 100 * (50 * impact.weight(10) + 30 * impact.weight(100)) / 80
        after = 100 * (50 * impact.weight(10) + 30 * impact.weight(25)) / 80
        self.assertAlmostEqual(week["scoreBefore"], before, places=1)
        self.assertAlmostEqual(week["scoreAfter"], after, places=1)
        pasta = next(t for t in week["terms"] if t["term"] == "pasta")
        self.assertEqual((pasta["before"], pasta["after"], pasta["moved"]), (100, 25, 75))
        cucina = next(t for t in week["terms"] if t["term"] == "cucina")
        self.assertEqual(cucina["moved"], 0)

    def test_too_few_days_after_is_not_a_verdict(self):
        result, _, _ = self.history(days_after=3)
        week, fortnight = result["windows"]
        self.assertEqual((week["daysAfter"], week["enough"]), (3, False))
        self.assertEqual((fortnight["daysBefore"], fortnight["daysAfter"], fortnight["enough"]), (14, 3, False))
        self.assertIsNotNone(week["scoreAfter"])  # the numbers so far are still shown

    def test_terms_entering_and_leaving_the_results_are_listed_apart(self):
        change = {"appId": ACME, "scope": "it", "country": "IT", "day": day(3), "fields": {}, "added": [], "removed": []}
        ranks = []
        for offset in range(6):
            ranks.append({"term": "pasta", "country": "IT", "day": day(offset), "rank": None if offset < 3 else 30})
            ranks.append({"term": "bake", "country": "IT", "day": day(offset), "rank": 80 if offset < 3 else None})
            ranks.append({"term": "pane", "country": "IT", "day": day(offset), "rank": None})
        [week, _] = impact.impact(change, ranks, [])["windows"]
        self.assertEqual((week["entered"], week["left"]), (["pasta"], ["bake"]))

    def test_keyword_changes_are_judged_by_words(self):
        # "bake" → "pasta bake" with "pasta" already in: Apple's search gains no word.
        self.assertEqual(set(check.words("cucina,pasta,pasta bake")), {"cucina", "pasta", "bake"})
        rows = [{"app_id": 1, "scope": "it", "first_seen": "2026-10-22", "last_seen": "2026-10-31", "name": "Acme",
                 "subtitle": None, "keywords": "pasta,bake", "version": "1.0.0"},
                {"app_id": 1, "scope": "it", "first_seen": "2026-11-01", "last_seen": "2026-11-01", "name": "Acme",
                 "subtitle": None, "keywords": "pasta,pasta bake", "version": "1.0.0"}]
        [change] = impact.changes(rows)
        self.assertEqual((change["added"], change["removed"]), ([], []))
        self.assertIn("keywords", change["fields"])

    def test_a_term_never_ranked_has_no_movement(self):
        change = {"appId": ACME, "scope": "it", "country": "IT", "day": day(1), "fields": {}, "added": [], "removed": []}
        ranks = [{"term": "x", "country": "IT", "day": day(0), "rank": None}, {"term": "x", "country": "IT", "day": day(1), "rank": None}]
        [week, _] = impact.impact(change, ranks, [])["windows"]
        self.assertEqual(week["terms"], [{"term": "x", "before": None, "after": None, "rankedBefore": 0, "daysBefore": 1,
                                          "rankedAfter": 0, "daysAfter": 1, "moved": None}])


if __name__ == "__main__":
    unittest.main()
