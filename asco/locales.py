"""Which listing languages each storefront shows, from Apple's table "App Store localizations"
(developer.apple.com/help/app-store-connect/reference/app-store-localizations, read 2026-10-23).

A storefront has a default language and may have additional ones. The App Store searches the listing in each of
them that the app has filled in, so an additional language is more room for words: another name, subtitle and
keywords field (160 characters) in the same country. Words repeated across a storefront's languages are indexed
once, and the room they take is wasted. Apple changes the table now and then: check it before a big decision.

Locales are App Store Connect's codes. Countries without additional languages show the default only. Which of
them an app has comes from App Store Connect: a storefront shows the app's primary language where the app lacks
the storefront's default one.
"""
from . import check

UK, US = "en-GB", "en-US"
_AR, _FR, _ES = "ar-SA", "fr-FR", "es-MX"
INDIA = ["bn-BD", "gu-IN", "hi", "kn-IN", "ml-IN", "mr-IN", "or-IN", "pa-IN", "ta-IN", "te-IN", "ur-PK"]

# country → (default, [additional]); countries left out show English (U.K.) only.
STOREFRONTS = {
    "DZ": (UK, [_AR, _FR]), "AR": (_ES, [UK]), "AU": ("en-AU", [UK]), "AT": ("de-DE", [UK]), "BH": (UK, [_AR]),
    "BE": (UK, ["nl-NL", _FR]), "BZ": (UK, [_ES]), "BJ": (UK, [_FR]), "BO": (_ES, [UK]), "BA": (UK, ["hr"]),
    "BR": ("pt-BR", [UK]), "BF": (UK, [_FR]), "KH": (UK, [_FR]), "CM": (_FR, [UK]), "CA": ("en-CA", ["fr-CA"]),
    "TD": (UK, [_FR]), "CL": (_ES, [UK]), "CN": ("zh-Hans", [UK]), "CO": (_ES, [UK]), "CD": (UK, [_FR]),
    "CG": (UK, [_FR]), "CR": (_ES, [UK]), "CI": (_FR, [UK]), "HR": (UK, ["hr"]), "CY": (UK, ["el", "tr"]),
    "CZ": (UK, ["cs"]), "DK": (UK, ["da"]), "DO": (_ES, [UK]), "EC": (_ES, [UK]), "EG": (UK, [_AR, _FR]),
    "SV": (_ES, [UK]), "FI": (UK, ["fi"]), "FR": (_FR, [UK]), "GA": (_FR, [UK]), "DE": ("de-DE", [UK]),
    "GR": (UK, ["el"]), "GT": (_ES, [UK]), "GW": (UK, [_FR]), "GY": (UK, [_FR]), "HN": (_ES, [UK]),
    "HK": ("zh-Hant", [UK]), "HU": (UK, ["hu"]), "IN": (UK, INDIA), "ID": (UK, ["id"]), "IQ": (UK, [_AR]),
    "IL": (UK, ["he"]), "IT": ("it", [UK]), "JP": ("ja", [US]), "JO": (UK, [_AR]), "KW": (UK, [_AR]),
    "LA": (UK, [_FR]), "LB": (UK, [_AR, _FR]), "LY": (UK, [_AR]), "LU": (UK, [_FR, "de-DE"]),
    "MO": ("zh-Hant", [UK]), "MG": (UK, [_FR]), "MY": (UK, ["ms"]), "ML": (UK, [_FR]), "MR": (UK, [_AR, _FR]),
    "MU": (UK, [_FR]), "MX": (_ES, [UK]), "ME": (UK, ["hr"]), "MA": (UK, [_AR, _FR]), "NL": ("nl-NL", [UK]),
    "NZ": ("en-AU", [UK]), "NI": (_ES, [UK]), "NE": (UK, [_FR]), "NO": (UK, ["no"]), "OM": (UK, [_AR]),
    "PK": (UK, ["ur-PK"]), "PA": (_ES, [UK]), "PY": (_ES, [UK]), "PE": (_ES, [UK]), "PL": (UK, ["pl"]),
    "PT": ("pt-PT", [UK]), "QA": (UK, [_AR]), "KR": ("ko", [UK]), "RO": (UK, ["ro"]), "RU": ("ru", [UK, "uk"]),
    "RW": (UK, [_FR]), "SA": (UK, [_AR]), "SN": (UK, [_FR]), "RS": (UK, ["hr"]), "SC": (UK, [_FR]),
    "SG": (UK, ["zh-Hans"]), "SK": (UK, ["sk"]), "SI": (UK, ["sl-SI"]), "ES": ("es-ES", ["ca", UK]),
    "SR": (UK, ["nl-NL"]), "SE": ("sv", [UK]), "CH": ("de-DE", [UK, _FR, "it"]), "TW": ("zh-Hant", [UK]),
    "TH": (UK, ["th"]), "TT": (UK, [_FR]), "TN": (UK, [_AR, _FR]), "TR": (UK, ["tr"]), "UA": (UK, ["ru", "uk"]),
    "AE": (UK, [_AR]), "US": (US, [_AR, "zh-Hans", "zh-Hant", _FR, "ko", "pt-BR", "ru", _ES, "vi"]),
    "UY": (UK, [_ES]), "VE": (_ES, [UK]), "VN": (UK, ["vi"]), "YE": (UK, [_AR]),
}


def shown_in(country):
    """[default, *additional] locales of a storefront."""
    default, additional = STOREFRONTS.get(country.upper(), (UK, []))
    return [default, *additional]


def storefronts_of(locale):
    """The countries whose search a locale's listing feeds."""
    return sorted(c for c in STOREFRONTS if locale in shown_in(c))


def searched(country, filled, primary=None):
    """The locales whose texts a storefront's search reads for an app that has `filled`, default first: the
    storefront's languages the app has, and its primary language in place of a default one it lacks."""
    shown = shown_in(country)
    out = [locale for locale in shown if locale in filled]
    if shown[0] not in filled and primary and primary not in out:
        out.insert(0, primary)
    return out


def reached(scope, countries, filled, primary=None):
    """Which of `countries` a listing scope reaches: "store:<country>" its own, a locale every country whose
    search reads it."""
    if scope.startswith("store:"):
        return [scope.split(":", 1)[1]]
    return [country for country in countries if scope in searched(country, filled, primary)]


def plan(country, listings, primary=None):
    """One storefront's languages against the app's listings ({locale: {name, subtitle, keywords}}):
    [{locale, role, filled, words}], the words shared across them (indexed once, room wasted), the empty ones, and
    `instead`: the primary language shown in place of an empty default one."""
    rows, seen, repeated = [], {}, set()
    shown = shown_in(country)
    instead = primary if shown[0] not in listings and primary in listings and primary not in shown else None
    for index, locale in enumerate(shown + ([instead] if instead else [])):
        texts = listings.get(locale)
        words = set()
        if texts:
            for field in ("name", "subtitle", "keywords"):
                words |= set(check.words(texts.get(field) or "")) - check.NOISE
        for word in words:
            if word in seen:
                repeated.add(word)
            seen.setdefault(word, locale)
        role = "default" if index == 0 else "primary" if locale == instead else "additional"
        rows.append({"locale": locale, "role": role, "filled": bool(texts), "words": len(words)})
    return {"country": country.upper(), "locales": rows, "repeated": sorted(repeated),
            "empty": [r["locale"] for r in rows if not r["filled"]], "instead": instead}
