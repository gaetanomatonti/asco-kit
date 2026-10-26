"""asco/locales.py: Apple's storefront languages, and one storefront's plan against an app's listings."""
import unittest

from asco import locales


class Table(unittest.TestCase):
    def test_storefronts_from_apples_table(self):
        self.assertEqual(locales.shown_in("it"), ["it", "en-GB"])
        self.assertEqual(locales.shown_in("CH"), ["de-DE", "en-GB", "fr-FR", "it"])
        self.assertEqual(locales.shown_in("GB"), ["en-GB"])  # not in the table: English (U.K.) only
        self.assertIn("es-MX", locales.shown_in("US"))
        self.assertEqual(locales.storefronts_of("it"), ["CH", "IT"])

    def test_every_locale_is_an_app_store_connect_code(self):
        known = {"en-GB", "en-US", "en-AU", "en-CA", "fr-FR", "fr-CA", "es-MX", "es-ES", "it", "de-DE", "pt-BR",
                 "pt-PT", "nl-NL", "ja", "ko", "zh-Hans", "zh-Hant", "ar-SA", "ru", "uk", "vi", "ca", "hr", "cs",
                 "da", "fi", "el", "tr", "hu", "id", "he", "ms", "no", "pl", "ro", "sk", "sl-SI", "sv", "th",
                 *locales.INDIA}
        for country, (default, additional) in locales.STOREFRONTS.items():
            self.assertLessEqual({default, *additional}, known, country)


class Searched(unittest.TestCase):
    def test_the_apps_languages_a_storefront_reads(self):
        filled = {"en-US", "it", "de-DE"}
        self.assertEqual(locales.searched("IT", filled, "en-US"), ["it"])
        # No Japanese: Japan shows the primary language instead, and reads the US English it lists too.
        self.assertEqual(locales.searched("JP", filled, "en-US"), ["en-US"])
        self.assertEqual(locales.searched("CH", filled, "en-US"), ["de-DE", "it"])
        self.assertEqual(locales.searched("FR", filled, "it"), ["it"])

    def test_which_countries_a_scope_reaches(self):
        countries, filled = ["IT", "US", "CH", "SE"], {"it", "en-US", "sv"}
        self.assertEqual(locales.reached("store:IT", countries, filled, "en-US"), ["IT"])
        self.assertEqual(locales.reached("it", countries, filled, "en-US"), ["IT", "CH"])
        # Sweden's default is Swedish (sv), not El Salvador's SV: its search reads it there.
        self.assertEqual(locales.reached("sv", countries, filled, "en-US"), ["SE"])
        # CH has no German, French or English (U.K.) here: the primary language is shown in its place.
        self.assertEqual(locales.reached("en-US", countries, filled, "en-US"), ["US", "CH"])


class Plan(unittest.TestCase):
    def test_empty_languages_and_words_repeated_across_them(self):
        listings = {"it": {"name": "Acme: Visual Recipes", "subtitle": "Creative Sourdough",
                           "keywords": "cucina,dessert,topping,app"},
                    "en-GB": {"name": "Acme", "subtitle": "Sourdough Recipes", "keywords": "topping,pasta,app"}}
        plan = locales.plan("IT", listings)
        self.assertEqual([(r["locale"], r["role"], r["filled"]) for r in plan["locales"]],
                         [("it", "default", True), ("en-GB", "additional", True)])
        self.assertEqual(plan["repeated"], ["acme", "recipes", "sourdough", "topping"])  # "app" is noise anyway
        self.assertEqual(locales.plan("IT", {"it": listings["it"]})["empty"], ["en-GB"])

    def test_the_primary_language_shown_instead_of_an_empty_default(self):
        plan = locales.plan("FR", {"en-US": {"name": "Acme", "keywords": "recipes"}}, primary="en-US")
        self.assertEqual(plan["instead"], "en-US")
        self.assertEqual([(r["locale"], r["role"], r["filled"]) for r in plan["locales"]],
                         [("fr-FR", "default", False), ("en-GB", "additional", False), ("en-US", "primary", True)])


if __name__ == "__main__":
    unittest.main()
