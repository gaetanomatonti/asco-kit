"""asco/hints.py on App Store suggestions shaped like the answers of 2026-10-24 (Italy)."""
import plistlib
import unittest
import urllib.parse

from asco import hints, report, suggest
from support import Answer, Opener

# What the Italian store suggested for each prefix (cut to what the tests need).
SUGGESTED = {"sc": ["scuola facile", "scontrini"], "so": ["sony", "solitaire"], "sou": ["soul", "sound"],
             "sour": ["sour patch", "source", "sour cream", "sourdough", "sourcetree"],
             "cu": ["cuffie", "cuoco", "cucina app"]}


def store(request):
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request["url"]).query))
    answer = Answer(200)
    answer.text = plistlib.dumps({"title": "Suggestions", "hints": [{"term": t, "url": "…"} for t in SUGGESTED.get(query["term"], [])]})
    return answer


class Reach(unittest.TestCase):
    def test_the_first_prefix_that_suggests_the_term_and_its_place(self):
        opener = Opener(store)
        self.assertEqual(hints.reach("Sourdough", "it", opener), {"prefix": 4, "position": 4, "of": 5})
        self.assertIn("143450,29", str(opener.requests[0]))

    def test_a_longer_search_opening_with_the_term_counts(self):
        self.assertEqual(hints.reach("cucina", "IT", Opener(store)), {"prefix": 2, "position": 3, "of": 3})
        self.assertIsNone(hints.reach("cuocolibro", "IT", Opener(store)))  # "cuoco" isn't "cuocolibro"

    def test_never_suggested_is_none_after_typing_it_all(self):
        opener = Opener(store)
        self.assertIsNone(hints.reach("pasta", "IT", opener))
        self.assertEqual(len(opener.requests), 4)  # pa, pas, past, pasta

    def test_unknown_storefront_and_a_broken_answer(self):
        with self.assertRaises(RuntimeError):
            hints.suggestions("sc", "ZZ", Opener(store))
        with self.assertRaises(RuntimeError):
            hints.suggestions("sc", "IT", Opener(lambda request: Answer(200, {"not": "a plist"})))


class Estimate(unittest.TestCase):
    def test_letters_typed_weigh_most_and_length_doesnt_help(self):
        self.assertEqual(hints.estimate("x", {"prefix": 2, "position": 1, "of": 10}), 100)
        self.assertEqual(hints.estimate("pasta", None), 0)
        short = hints.estimate("sourdough", {"prefix": 4, "position": 3, "of": 10})
        long = hints.estimate("batchcooking", {"prefix": 6, "position": 3, "of": 10})
        self.assertGreater(short, long)
        self.assertGreater(hints.estimate("a", {"prefix": 4, "position": 1, "of": 10}),
                           hints.estimate("a", {"prefix": 4, "position": 9, "of": 10}))


class Uses(unittest.TestCase):
    def test_a_term_the_autocomplete_suggests_isnt_weak(self):
        self.assertTrue(suggest.weak({"term": "bake", "popularity": None, "rank": None}))
        self.assertFalse(suggest.weak({"term": "bake", "popularity": None, "rank": None, "demand": 79}))
        self.assertTrue(suggest.weak({"term": "bake", "popularity": None, "rank": None, "demand": 0}))

    def test_the_report_counts_only_terms_nobody_seems_to_type(self):
        ranks = [{"day": "2026-11-14", "term": t, "country": "IT", "rank": None, "depth": 200}
                 for t in ("a", "b", "c", "d", "e")]
        data = {"by_source": [], "by_country": [], "sales": [], "ranks": ranks, "popularity": [], "ratings": [],
                "reviews": []}
        self.assertIn("weak-keywords", [a["kind"] for a in report.build(7, **data)["actions"]])
        demand = {("a", "IT"): {"estimate": 70}}
        result = report.build(7, **data, demand=demand)
        self.assertEqual([t["term"] for t in result["terms"]["unlistedUnranked"]], ["b", "c", "d", "e"])
        self.assertNotIn("weak-keywords", [a["kind"] for a in result["actions"]])  # four: under the threshold


if __name__ == "__main__":
    unittest.main()
