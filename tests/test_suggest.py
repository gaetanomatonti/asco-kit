"""asco/suggest.py's rules, on the cases Acme's first runs got wrong (Italy and the US, 2026-10-23)."""
import unittest

from asco import suggest


def candidate(term, popularity=None, rank=None, relevance=0.0, sources="apple-ads", brand=False, barrier=100):
    return {"term": term, "popularity": popularity, "rank": rank, "relevance": relevance, "sources": sources,
            "brand": brand, "barrier": barrier}


class Score(unittest.TestCase):
    def test_demand_over_difficulty_and_a_bonus_within_reach(self):
        self.assertGreater(suggest.score(50, 10), suggest.score(50, 10000))
        self.assertEqual(suggest.score(60, 90, rank=12), round(60 / 2 * 4 / 3, 2))
        self.assertEqual(suggest.score(60, 90, rank=80), 30.0)


class Brand(unittest.TestCase):
    def test_a_search_for_one_apps_name(self):
        self.assertTrue(suggest.is_brand("hello fresh", [{"trackName": "HelloFresh: Meal Kit"}]))
        self.assertFalse(suggest.is_brand("dessert", [{"trackName": "Dessert Maker"}], own_words={"dessert"}))


class Relevance(unittest.TestCase):
    def test_share_of_results_in_the_apps_categories(self):
        results = [{"primaryGenreName": "Lifestyle"}] * 3 + [{"primaryGenreName": "Utilities"}] * 7
        self.assertEqual(suggest.relevance(results, {"Lifestyle"}), 0.3)
        self.assertEqual(suggest.relevance([], {"Lifestyle"}), 0.0)


class Field(unittest.TestCase):
    def ranked(self, *candidates):
        return suggest.rank_candidates(list(candidates), listing_words={"sourdough", "recipes"})

    def test_apple_ads_terms_need_relevance_the_apps_own_words_dont(self):
        ranked = self.ranked(candidate("panetteria", 55, relevance=0.33),       # a bakery app's search
                             candidate("assaggi", 40, sources="tracked"),
                             candidate("dessert", 56, relevance=0.6))
        self.assertEqual(suggest.field(ranked), "dessert,assaggi")

    def test_brands_covered_terms_and_noise_stay_out(self):
        ranked = self.ranked(candidate("mulino pane", 73, relevance=0.9, brand=True),
                             candidate("sourdough", 60, relevance=0.9),
                             candidate("dessert gratis", 52, relevance=0.9))
        self.assertEqual(suggest.field(ranked, name="Acme"), "dessert")

    def test_keeps_the_current_words_and_grows_into_the_room_left(self):
        ranked = self.ranked(candidate("piatti", 48, sources="tracked"), candidate("pasta", 30, sources="tracked"))
        self.assertEqual(suggest.field(ranked, keep=["cucina", "pasta"], limit=20), "cucina,pasta,piatti")
        self.assertEqual(suggest.field(ranked, keep=["cucina", "pasta"], limit=12), "cucina,pasta")

    def test_the_current_entries_stay_as_they_are(self):
        ranked = self.ranked(candidate("dessert", 56, relevance=0.6))
        self.assertEqual(suggest.field(ranked, keep=["mp3", "l'oreal", "war", "pasta bake"]),
                         "mp3,l'oreal,war,pasta bake,dessert")

    def test_stopwords_are_the_countrys_languages(self):
        ranked = self.ranked(candidate("war", 50, relevance=0.9), candidate("die", 50, relevance=0.9))
        self.assertEqual(suggest.field(ranked, stop=suggest.stopwords("US")), "die,war")
        self.assertEqual(suggest.field(ranked, stop=suggest.stopwords("DE")), "")

    def test_skips_words_the_name_or_subtitle_already_hold(self):
        ranked = self.ranked(candidate("flavours", 40, sources="tracked"), candidate("salad", 40, sources="tracked"))
        self.assertEqual(suggest.field(ranked, subtitle="Creative Sourdough & Flavours"), "salad")

    def test_weak_candidates_are_not_added(self):
        ranked = self.ranked(candidate("amazing", sources="reviews"), candidate("grill", 30, sources="tracked"))
        self.assertEqual(suggest.field(ranked), "grill")


class Weak(unittest.TestCase):
    def test_a_weak_phrase_says_nothing_about_its_words(self):
        # "ricette veloci" earns nothing, "cucina" alone is popular: only words weak on their own are flagged.
        ranked = [candidate("ricette veloci", sources="tracked"), candidate("cucina", 52, sources="tracked"),
                  candidate("bake", sources="tracked")]
        self.assertEqual(suggest.weak_words("cucina,bake,pasta", ranked), ["bake"])


class ReviewWords(unittest.TestCase):
    def test_common_praise_isnt_a_keyword(self):
        reviews = [{"title": "Amazing", "body": "great recipes app, love the toppings"},
                   {"title": "Best", "body": "toppings and recipes"}]
        self.assertEqual(suggest.review_words(reviews, suggest.stopwords("US")), [("recipes", 2), ("toppings", 2)])


if __name__ == "__main__":
    unittest.main()
