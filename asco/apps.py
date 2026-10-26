"""Changes to apps.toml from commands: add or remove an app, its keywords, its competitors.

tomllib only reads, so the file is written back here: one table per app in a fixed order of keys, long
lists wrapped, competitors annotated with their names when known. Comments written by hand are not kept,
except this file's own header.
"""
import json
import tomllib

from . import config

HEADER = "# The apps asco-kit follows. Edit by hand or with `asco app`, `asco keywords`, `asco competitors`.\n"
ORDER = ("id", "account", "countries", "genre", "competitors", "dashboard", "testflight")

# App Store categories (iTunes' primaryGenreName) that clearly match an Apple Ads genre. Anything else
# needs --genre: Apple Ads' genres are coarser, and a guess would put popularity in the wrong category.
GENRE_OF = {
    "Business": "BUSINESS", "Education": "EDUCATION", "Entertainment": "ENTERTAINMENT", "Finance": "FINANCE",
    "Food & Drink": "FOOD_DRINK", "Games": "GAMES", "Health & Fitness": "HEALTH_FITNESS", "Lifestyle": "LIFESTYLE",
    "Photo & Video": "PHOTO_VIDEO", "Productivity": "PRODUCTIVITY_UTILITIES", "Utilities": "PRODUCTIVITY_UTILITIES",
    "Shopping": "SHOPPING", "Social Networking": "SOCIAL_NETWORKING", "Sports": "SPORTS", "Travel": "TRAVEL",
}


def load():
    return config.read_toml("apps.toml")


def value(item):
    if isinstance(item, str):
        return json.dumps(item, ensure_ascii=False)  # a TOML basic string uses JSON's escapes
    if isinstance(item, bool):
        return "true" if item else "false"
    return str(item)


def array(items, indent):
    """A TOML array, wrapped at about 110 characters with continuation lines aligned under the first item."""
    parts = [value(item) for item in items]
    lines, line = [], "["
    for index, part in enumerate(parts):
        piece = part + ("," if index < len(parts) - 1 else "]")
        if len(line) + len(piece) + indent > 110 and line != "[":
            lines.append(line.rstrip())
            line = " " + " " * indent
        line += piece + " "
    lines.append(line.rstrip() if parts else "[]")
    return "\n".join(lines)


def render(apps, names=None):
    names = names or {}
    out = [HEADER]
    for name, table in apps.items():
        out.append(f"\n[{name}]\n")
        keys = [k for k in ORDER if k in table] + sorted(k for k in table if k not in ORDER and k != "keywords"
                                                          and not isinstance(table[k], dict))
        for key in keys:
            item = table[key]
            if isinstance(item, list):
                line = f"{key} = {array(item, len(key) + 3)}"
                known = [names[i] for i in item if i in names] if key == "competitors" else []
                if known and len(known) == len(item):
                    line += f"  # {', '.join(known)}"
                out.append(line + "\n")
            else:
                out.append(f"{key} = {value(item)}\n")
        keywords = table.get("keywords")
        if isinstance(keywords, list):
            out.append(f"keywords = {array(keywords, 11)}\n")
        elif isinstance(keywords, dict):
            out.append(f"\n[{name}.keywords]\n")
            for country, terms in keywords.items():
                out.append(f"{country} = {array(terms, len(country) + 3)}\n")
        # Other tables (the report's thresholds): flat, one value a line.
        for key in sorted(k for k, v in table.items() if isinstance(v, dict) and k != "keywords"):
            out.append(f"\n[{name}.{key}]\n" + "".join(f"{k} = {value(v)}\n" for k, v in table[key].items()))
    return "".join(out)


def save(apps, names=None):
    text = render(apps, names)
    for name, table in tomllib.loads(text).items():
        config.App(name, table)  # what is written reads back, checked before the file changes
    config.write_text("apps.toml", text)


def valid_name(name):
    return name.replace("-", "").replace("_", "").isalnum() and name.isascii() and name == name.lower()


def add_terms(table, terms, country=None):
    """Adds terms (lowercase, no duplicates, in the order given) for one country or every country of the app.
    Returns the terms actually added per country."""
    terms = [t.strip().lower() for t in terms if t.strip()]
    countries = table.get("countries", ["US"])
    keywords = table.get("keywords", [])
    if country and isinstance(keywords, list):
        # A list is every country's: split it per country before giving one country its own.
        keywords = {c: list(keywords) for c in countries}
    added = {}
    if isinstance(keywords, list):
        new = [t for t in dict.fromkeys(terms) if t not in keywords]
        keywords = keywords + new
        added = {c: new for c in countries}
    else:
        for c in ([country.upper()] if country else countries):
            current = keywords.get(c, [])
            new = [t for t in dict.fromkeys(terms) if t not in current]
            keywords[c] = current + new
            added[c] = new
    table["keywords"] = keywords
    return added


def remove_terms(table, terms, country=None):
    terms = {t.strip().lower() for t in terms}
    keywords = table.get("keywords", [])
    removed = {}
    if isinstance(keywords, list) and not country:
        removed = {c: [t for t in keywords if t in terms] for c in table.get("countries", ["US"])}
        table["keywords"] = [t for t in keywords if t not in terms]
        return removed
    if isinstance(keywords, list):
        keywords = {c: list(keywords) for c in table.get("countries", ["US"])}
    for c in ([country.upper()] if country else list(keywords)):
        removed[c] = [t for t in keywords.get(c, []) if t in terms]
        keywords[c] = [t for t in keywords.get(c, []) if t not in terms]
    table["keywords"] = keywords
    return removed
