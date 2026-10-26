"""Checks on a listing's searchable fields before anyone proposes it: App Store Connect's limits, and the
rules of how the App Store indexes name, subtitle and keywords.

- Problems: over a limit, spaces around the keywords' commas, an empty keyword.
- Warnings: a keyword already in the name or subtitle (indexed once, the room is wasted), a keyword
  repeated, words Apple ignores or forbids ("app", "free", Apple's trademarks), room left unused.
"""
import re

LIMITS = {"name": 30, "subtitle": 30, "keywords": 100, "promotionalText": 170, "description": 4000,
          "whatsNew": 4000}
# Words the App Store doesn't need in keywords (indexed anyway, or not allowed).
NOISE = {"app", "apps", "free", "gratis", "gratuito", "gratuita", "gratuit", "gratuite", "kostenlos", "grátis",
         "iphone", "ipad", "apple", "ios"}


def words(text):
    """The words the App Store indexes in a field: split at spaces and marks, lowercase, a lone Latin letter left out
    (a single Chinese or Japanese character is a word). A Chinese or Japanese name without spaces stays one word."""
    return [word for word in re.split(r"[\s,&/+\-–—:|·、，]+", (text or "").lower()) if len(word) > 1 or not word.isascii()]


def check(name=None, subtitle=None, keywords=None, **others):
    problems, warnings = [], []
    fields = {"name": name, "subtitle": subtitle, "keywords": keywords, **others}
    for field, value in fields.items():
        if value is not None and field in LIMITS and len(value) > LIMITS[field]:
            problems.append(f"{field} is {len(value)} characters, the limit is {LIMITS[field]}")
    if keywords is not None:
        if re.search(r"\s,|,\s", keywords):
            problems.append("keywords: no spaces around commas (each one is a character lost)")
        terms = [term.strip().lower() for term in keywords.split(",")]
        if any(not term for term in terms):
            problems.append("keywords: an empty keyword (two commas in a row, or one at an end)")
        indexed = set(words(name)) | set(words(subtitle))
        seen = set()
        for term in terms:
            for word in words(term):
                if word in indexed:
                    warnings.append(f"keywords: {word!r} is already in the name or subtitle")
                elif word in seen:
                    warnings.append(f"keywords: {word!r} is repeated")
                if word in NOISE:
                    warnings.append(f"keywords: {word!r} adds nothing (or isn't allowed)")
                seen.add(word)
        room = LIMITS["keywords"] - len(keywords)
        if room >= 10:
            warnings.append(f"keywords: {room} characters unused")
    # A word repeated three times, or twice in the name, is still one warning.
    return {"problems": problems, "warnings": list(dict.fromkeys(warnings)),
            "length": {field: len(value) for field, value in fields.items() if value is not None}}
