"""asco: App Store keyword research and tracking for any app, from the command line.

Every command prints a table, or JSON with --json (what agents read). Run `asco <command> --help`.
"""
import argparse
import datetime
import functools
import json
import os
import sys
import time

from . import (ads, analytics, apps, appstore, asc, assets, campaigns, check, config, crashes, events, hints, history, impact, keys,
               listing, manage, locales, packs, report, reviews, sales, schedule, suggest, testflight, webpage)


def split_list(text, upper=False):
    """A comma-separated option's items, trimmed, none empty."""
    return [item.strip().upper() if upper else item.strip() for item in (text or "").split(",") if item.strip()]


def countries_for(args, app=None):
    return split_list(getattr(args, "country", None), upper=True) or (app.countries if app else ["US"])


def table(rows, columns):
    if not rows:
        print("(nothing)")
        return
    cells = [[("" if row.get(c) is None else str(row.get(c))) for c in columns] for row in rows]
    widths = [max(len(c), *(len(r[i]) for r in cells)) for i, c in enumerate(columns)]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    for r in cells:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths)))


def output(args, data, rows=None, columns=None):
    if args.json or rows is None:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        table(rows, columns)


# Commands

def competitor_names(ids):
    """Names of apps from what `track` last saw of them (no network), for apps.toml's comments."""
    database = history.connect()
    names = {}
    for app_id in ids:
        rows = [r for r in history.listings(database, app_id) if r["scope"].startswith("store:") and r["name"]]
        if rows:
            names[app_id] = max(rows, key=lambda r: r["last_seen"])["name"]
    return names


def editing(name):
    """Runs a command that reads, changes and writes back a settings file under that file's lock (config.locked)."""
    def wrap(command):
        @functools.wraps(command)
        def locked(args):
            with config.locked(name):
                return command(args)
        return locked
    return wrap


def save_apps(table):
    ids = {i for entry in table.values() for i in entry.get("competitors", [])}
    apps.save(table, competitor_names(ids))


@editing("apps.toml")
def cmd_app_add(args):
    name, app_id = args.words[1], args.words[2]
    if not apps.valid_name(name):
        raise RuntimeError(f"{name!r}: a name of lowercase letters, digits, - or _ (it's how commands refer to the app)")
    if not app_id.isdigit():
        raise RuntimeError(f"{app_id!r} isn't an App Store ID: the digits after /id in the app's App Store link")
    table = apps.load()
    if name in table and not args.force:
        raise RuntimeError(f"{name} is already in apps.toml: --force replaces it")
    if any(int(entry["id"]) == int(app_id) for key, entry in table.items() if key != name):
        raise RuntimeError(f"App {app_id} is already in apps.toml under another name")
    countries = split_list(args.country, upper=True) or ["US"]
    store, found = appstore.Store(), None
    for country in countries if not args.unreleased else ():
        results = store.lookup([app_id], country)
        if not results:
            raise RuntimeError(f"App {app_id} isn't on the App Store in {country} (--unreleased if it isn't out yet)")
        found = found or results[0]
    # Not out yet: App Store Connect knows it, the App Store doesn't. Its genre comes with --genre, or later.
    found = found or {"trackName": f"App {app_id} (not on the App Store yet)", "primaryGenreName": None}
    genre = args.genre or apps.GENRE_OF.get(found.get("primaryGenreName"))
    if not genre and not args.unreleased:
        raise RuntimeError(f"{found.get('trackName')} is in {found.get('primaryGenreName')!r}, which has no clear Apple "
                           f"Ads genre: pass --genre ({', '.join(config.GENRES)})")
    accounts = config.read_toml("accounts.toml")
    account = args.account or (next(iter(accounts)) if len(accounts) == 1 else None)
    if account and account not in accounts:
        raise RuntimeError(f"No account {account!r} in accounts.toml (known: {', '.join(accounts) or 'none'})")
    entry = {"id": int(app_id), "countries": countries, **({"genre": genre} if genre else {})}
    if account:
        entry["account"] = account
    if args.dashboard:
        entry["dashboard"] = args.dashboard
    if args.testflight:
        entry["testflight"] = args.testflight
    # --force updates what was given and keeps what was followed: keywords, competitors, the dashboard.
    previous = table.get(name, {}) if args.force else {}
    table[name] = {"competitors": [], "keywords": [], **previous, **entry}
    save_apps(table)
    print(f"{name}: {found.get('trackName')} ({found.get('primaryGenreName') or 'no category'} → {genre or 'no genre'}), "
          f"{', '.join(countries)}"
          + (f", account {account}" if account else ", no account: public data only"))
    print(f"Next: asco keywords add {name} <terms…>, asco competitors add {name} <ids…>")


def cmd_app_list(args):
    rows = [{"name": name, "id": app.id, "account": app.account, "countries": ",".join(app.countries),
             "keywords": sum(len(app.keywords(c)) for c in app.countries), "competitors": len(app.competitors),
             "dashboard": "yes" if app.dashboard else ""} for name, app in config.apps().items()]
    output(args, rows, rows, ["name", "id", "account", "countries", "keywords", "competitors", "dashboard"])


@editing("apps.toml")
def cmd_app_remove(args):
    name = args.words[1]
    table = apps.load()
    if name not in table:
        raise RuntimeError(f"No app {name!r} in apps.toml")
    del table[name]
    save_apps(table)
    print(f"Removed {name} from apps.toml. Its history stays in data.sqlite.")


def cmd_app(args):
    action = args.words[0]
    expected = {"add": 3, "list": 1, "remove": 2}
    if action in expected:
        if len(args.words) != expected[action]:
            raise RuntimeError({"add": "usage: asco app add <name> <App Store ID> [--country IT,US] [--account …]",
                                "list": "usage: asco app list", "remove": "usage: asco app remove <name>"}[action])
        return {"add": cmd_app_add, "list": cmd_app_list, "remove": cmd_app_remove}[action](args)
    if len(args.words) != 1:
        raise RuntimeError("usage: asco app <name or ID> | asco app add|list|remove …")
    args.app = action
    app = config.app(args.app)
    rows = []
    for country in countries_for(args, app):
        for result in appstore.Store().lookup([app.id], country):
            rows.append({"country": country, **appstore.summary(result)})
    output(args, rows, rows, ["country", "trackName", "bundleId", "userRatingCount", "averageUserRating", "version",
                              "currentVersionReleaseDate"])


# How many apps one Lookup asks for.
LOOKUP_BATCH = 50
# Seconds between two of Apple's web pages.
WEB_PAUSE = 1


def cmd_page(args):
    """Any app's public product page per country: one Lookup per country and 50 apps."""
    named = [config.app(word) for word in args.apps]
    ids = list(dict.fromkeys(app.id for app in named))
    countries = split_list(args.country, upper=True) or (len(named) == 1 and named[0].countries) or ["US"]
    store, rows, missing = appstore.Store(), [], []
    for country in countries:
        found = {}
        for start in range(0, len(ids), LOOKUP_BATCH):
            for result in store.lookup(ids[start:start + LOOKUP_BATCH], country):
                found[result.get("trackId")] = result
        for app_id in ids:
            if app_id not in found:
                continue
            row = {"country": country, **appstore.page(found[app_id])}
            if args.web:
                # Apple's web page, one per app and country: read slowly, and one that fails leaves the rest.
                try:
                    row["web"] = webpage.read(app_id, country, row["url"])
                except RuntimeError as error:
                    row["web"] = None
                    print(f"{app_id} in {country}: the web page wasn't read ({error})", file=sys.stderr)
                time.sleep(WEB_PAUSE)
            rows.append(row)
        missing += [f"{app_id} in {country}" for app_id in ids if app_id not in found]
    if missing:
        print(f"Not on the App Store: {', '.join(missing)}", file=sys.stderr)
    flat = [{**row, "iphone": len(row["screenshots"]["iphone"]), "ipad": len(row["screenshots"]["ipad"]),
             "subtitle": (row.get("web") or {}).get("subtitle"),
             "purchases": len((row.get("web") or {}).get("purchases") or [])} for row in rows]
    output(args, rows, flat, ["country", "id", "name", "genre", "ratings", "average", "version", "iphone", "ipad"]
           + (["subtitle", "purchases"] if args.web else []))


def cmd_search(args):
    rows = []
    for country in countries_for(args):
        for index, result in enumerate(appstore.Store().search(args.term, country, args.limit)):
            rows.append({"country": country, "rank": index + 1, **appstore.summary(result)})
    output(args, rows, rows, ["country", "rank", "trackName", "trackId", "userRatingCount", "averageUserRating",
                              "primaryGenreName"])


def cmd_rank(args):
    app = config.app(args.app)
    store, rows = appstore.Store(), []
    for country in countries_for(args, app):
        for term in args.terms or app.keywords(country):
            rows.append(store.rank(app.id, term, country))
    # For people: "–" for no place among the results, and the top apps as text rather than a list.
    shown = [{**r, "rank": r["rank"] or "–", "top": " · ".join(r["top"])} for r in rows]
    output(args, rows, shown, ["country", "term", "rank", "of", "top"])


def popularity_rows(rows):
    return [{"term": r["searchTerm"], "country": r["countryOrRegion"], "genre": r.get("genre"),
             "period": r.get("week") or r.get("month"), "popularity": r.get("searchPopularity1to100"),
             "tier": r.get("searchPopularity1to5"), "rankInGenre": r.get("rankInGenre"),
             "inGenre": r.get("searchPopularityInGenre")} for r in rows]


def cmd_popularity(args):
    app = config.app(args.app) if args.app else None
    client = ads.Ads(config.ads_account_for(app, args.account))
    terms = args.terms or (None if (args.top or args.contains) else
                           sorted({t for c in countries_for(args, app) for t in (app.keywords(c) if app else [])}))
    if not (terms or args.top or args.contains):
        raise RuntimeError("Name terms, or ask for --top N or --contains TEXT")
    genre = args.genre or (app.genre if app and (args.top or args.contains) else None)
    rows = client.popularity(countries_for(args, app), terms=terms, genre=genre,
                             granularity="MONTHLY" if args.monthly else "WEEKLY_SUN_SAT", top=args.top,
                             contains=args.contains)
    found = popularity_rows(rows)
    missing = sorted({t.lower() for t in terms or []} - {r["term"] for r in found})
    data = {"rows": found, "notListed": missing,
            "note": "Relative scores, not search volumes. Not listed means Apple doesn't rank the term among "
                    "a genre's searched terms that period, not that nobody searches it."}
    output(args, data, found, ["term", "country", "genre", "period", "popularity", "tier", "rankInGenre", "inGenre"])
    if not args.json and missing:
        print(f"\nNot listed by Apple: {', '.join(missing)}")


def listing_now(database, app_id, country):
    """The latest recorded listings `country`'s search reads ([snapshot], the language people see first first),
    from what App Store Connect showed `track`; [] before any."""
    filled = history.filled(database, app_id)
    return [filled[locale] for locale in locales.searched(country, filled, history.primary_locale(database, app_id))]


def keywords_suggest(args):
    """Candidates for one country, scored (asco/suggest.py), and a keywords field built from them."""
    if not args.country:
        raise RuntimeError("usage: asco keywords suggest <app> --country IT")
    app, country = config.app(args.app), args.country.upper()
    database, store = history.connect(), appstore.Store()
    # The field proposed is the first language's; the words every language it searches already holds are covered.
    searched = listing_now(database, app.id, country)
    current = searched[0] if searched else {}
    listing_words = set(suggest.words(" ".join(s.get(f) or "" for s in searched for f in ("name", "subtitle", "keywords"))))
    stop = suggest.stopwords(country)
    seeds = sorted({w for w in listing_words | {w for t in app.keywords(country) for w in suggest.words(t)}
                    if len(w) >= 3 and w not in stop})
    candidates = {}

    def add(term, source, popularity=None):
        term = " ".join(suggest.words(term))
        if not term or len(term.split()) > 3:
            return
        entry = candidates.setdefault(term, {"term": term, "popularity": None, "sources": set()})
        entry["sources"].add(source)
        if popularity is not None:
            entry["popularity"] = max(entry["popularity"] or 0, popularity)

    # Demand: Apple Ads terms that contain the app's own words (one request per word, paced by the client).
    try:
        client = ads.Ads(config.ads_account_for(app, None))
        for seed in seeds[:args.seeds]:
            for row in client.popularity([country], contains=seed):
                add(row["searchTerm"], "apple-ads", row.get("searchPopularity1to100"))
    except RuntimeError as error:
        print(f"Apple Ads popularity unavailable: {error}", file=sys.stderr)
    for term in app.keywords(country):
        add(term, "tracked")
    found = store.lookup([app.id] + app.competitors, country)
    for result in (r for r in found if r.get("trackId") != app.id):
        for word in suggest.words(result.get("trackName")):
            if len(word) >= 4 and word not in stop:
                add(word, "competitor-name")
    for word, _ in suggest.review_words(history.reviews_list(database, [app.id] + app.competitors, country=country), stop):
        add(word, "reviews")
    # Popularity Apple lists for single words met elsewhere (competitor names, reviews), from the history.
    known = {r["term"]: r["popularity"] for r in history.popularity(database, list(candidates), country) if r["popularity"]}
    for term, entry in candidates.items():
        if entry["popularity"] is None and term in known:
            entry["popularity"] = known[term]

    # Difficulty and the app's place, one search each (about 20 a minute): for the most popular Apple Ads terms,
    # and always for the app's own candidates (tracked terms, competitors' name words, the commonest review words),
    # which Apple may not list but people do type.
    by_demand = sorted(candidates.values(), key=lambda c: (-(c["popularity"] or 0), c["term"]))
    own = [c for c in by_demand if c["sources"] & suggest.OWN_SOURCES]
    ordered = own + [c for c in by_demand if c not in own][:args.top]
    genres = {r.get("primaryGenreName") for r in found} - {None}
    own_words = listing_words | {w for t in app.keywords(country) for w in suggest.words(t)}
    for entry in ordered:
        results = store.search(entry["term"], country)
        entry["barrier"] = (results[9].get("userRatingCount") or 0) if len(results) >= 10 else 0
        entry["rank"] = store.rank(app.id, entry["term"], country, results)["rank"]
        entry["brand"] = suggest.is_brand(entry["term"], results, own_words)
        entry["relevance"] = suggest.relevance(results, genres)
        entry["sources"] = ",".join(sorted(entry["sources"]))
    # Terms Apple doesn't list: the autocomplete's estimate, from the history or (--hints) read now.
    demands = history.demand(database, country=country)
    for entry in ordered:
        if entry["popularity"] is None:
            found = demands.get((entry["term"], country))
            if found is None and args.hints and country in hints.STOREFRONTS:
                try:
                    reach = hints.reach(entry["term"], country)
                    found = {"estimate": hints.estimate(entry["term"], reach)}
                    history.save_demand(database, entry["term"], country, reach, found["estimate"])
                    database.commit()
                except RuntimeError as error:
                    print(f"App Store suggestions unavailable: {error}", file=sys.stderr)
                    args.hints = False  # the rest of the candidates go without, rather than the whole run
            entry["demand"] = found["estimate"] if found else None
    database.commit()
    ranked = suggest.rank_candidates(ordered, listing_words)
    # The current field's entries as they are ("mp3", "l'oreal", "pasta bake"): kept, never re-split.
    now = [entry.strip().lower() for entry in (current.get("keywords") or "").split(",") if entry.strip()]
    proposed = suggest.field(ranked, current.get("name") or "", current.get("subtitle") or "", keep=now, stop=stop)
    added = [w for w in proposed.split(",") if w and w not in now]
    weak_now = suggest.weak_words(current.get("keywords") or "", ranked)
    # The best words the listing doesn't hold yet: what a weak word could be swapped for.
    better = list(dict.fromkeys(w for c in ranked if suggest.eligible(c) and not suggest.weak(c)
                                for w in suggest.words(c["term"]) if w not in listing_words
                                and w not in stop and w not in check.NOISE))[:10]
    verdict = check.check(name=current.get("name"), subtitle=current.get("subtitle"), keywords=proposed)
    result = {"country": country, "locale": current.get("scope"),
              "listing": {k: current.get(k) for k in ("name", "subtitle", "keywords")},
              "candidates": ranked, "proposedKeywords": proposed, "added": added, "weakNow": weak_now,
              "better": better,
              "check": verdict}
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    table([{**c, "popularity": c["popularity"] or "–", "demand": "–" if c.get("demand") is None else c["demand"],
            "rank": c["rank"] or "–", "covered": "yes" if c["covered"] else "",
            "brand": "brand" if c["brand"] else "", "use": "yes" if suggest.eligible(c) and not suggest.weak(c) else
            ("weak" if suggest.weak(c) else "")} for c in ranked],
          ["term", "popularity", "demand", "barrier", "rank", "relevance", "score", "covered", "brand", "use", "sources"])
    print(f"\nnow:      {current.get('keywords') or '(no listing recorded for this country)'}")
    print(f"proposed: {proposed} ({len(proposed)}/100)")
    print(f"  added: {', '.join(added) or '–'}")
    print(f"  weak now (no popularity, no autocomplete, not ranked; swap only if a better word wants the room): "
          f"{', '.join(weak_now) or '–'}")
    print(f"  best words not in the listing: {', '.join(better) or '–'}")
    for problem in verdict["problems"] + verdict["warnings"]:
        print(f"  {problem}")


def followed(args, table):
    """apps.toml's entry for args.app, in args.country if one is given."""
    if args.app not in table:
        raise RuntimeError(f"No app {args.app!r} in apps.toml: asco app add first")
    entry = table[args.app]
    if args.country and args.country.upper() not in entry.get("countries", []):
        raise RuntimeError(f"{args.app} isn't followed in {args.country.upper()}: its countries are {', '.join(entry.get('countries', []))}")
    return entry


def cmd_keywords(args):
    if args.action in ("add", "remove"):
        with config.locked("apps.toml"):
            return keywords_edit(args, apps.load())
    followed(args, apps.load())
    if args.action == "suggest":
        return keywords_suggest(args)
    if args.action == "list":
        app = config.app(args.app)
        print(json.dumps({c: app.keywords(c) for c in ([args.country.upper()] if args.country else app.countries)},
                         indent=2, ensure_ascii=False))
        return


def keywords_edit(args, table):
    """keywords add|remove, with apps.toml read under its lock."""
    entry = followed(args, table)
    if not args.terms:
        raise RuntimeError(f"usage: asco keywords {args.action} <app> <terms…> [--country IT]")
    changed = (apps.add_terms if args.action == "add" else apps.remove_terms)(entry, args.terms, args.country)
    save_apps(table)
    for country, terms in changed.items():
        print(f"{country}: {args.action} {', '.join(terms) or 'nothing (already so)'}")
    if args.action == "add" and any(changed.values()):
        print(f"Their popularity over the last year: asco backfill {args.app}")


@editing("apps.toml")
def cmd_competitors_edit(args):
    action, name, ids = args.words[0], args.words[1] if len(args.words) > 1 else None, args.words[2:]
    table = apps.load()
    if not name or name not in table or not ids or not all(i.isdigit() for i in ids):
        raise RuntimeError(f"usage: asco competitors {action} <app in apps.toml> <App Store IDs…>")
    entry = table[name]
    current = [int(i) for i in entry.get("competitors", [])]
    ids = [int(i) for i in ids]
    if action == "add":
        country = entry.get("countries", ["US"])[0]
        found = {r["trackId"]: r.get("trackName") for r in appstore.Store().lookup(ids, country)}
        missing = [i for i in ids if i not in found]
        if missing:
            raise RuntimeError(f"Not on the App Store in {country}: {', '.join(map(str, missing))}")
        if int(entry["id"]) in ids:
            raise RuntimeError("An app isn't its own competitor")
        entry["competitors"] = current + [i for i in ids if i not in current]
        save_apps(table)
        print("\n".join(f"+ {found[i]} ({i})" for i in ids if i not in current) or "Already followed")
    else:
        entry["competitors"] = [i for i in current if i not in ids]
        save_apps(table)
        print(f"Removed {', '.join(str(i) for i in ids if i in current) or 'nothing'}. Their history stays.")


def cmd_competitors(args):
    if args.words[0] in ("add", "remove"):
        return cmd_competitors_edit(args)
    if not all(w.isdigit() for w in args.words[1:]):
        raise RuntimeError("usage: asco competitors <app> [IDs…] | asco competitors add|remove <app> <IDs…>")
    args.app, args.ids = args.words[0], [int(w) for w in args.words[1:]]
    app = config.app(args.app)
    ids = [app.id] + (args.ids or app.competitors)
    rows = []
    for country in countries_for(args, app):
        for result in appstore.Store().lookup(ids, country):
            rows.append({"country": country, "self": result.get("trackId") == app.id, **appstore.summary(result)})
    rows.sort(key=lambda r: (r["country"], -(r.get("userRatingCount") or 0)))
    output(args, rows, rows, ["country", "trackName", "trackId", "userRatingCount", "averageUserRating", "version",
                              "currentVersionReleaseDate", "primaryGenreName"])


def lookups(store, app):
    """{country: iTunes Lookup results} for the app and its competitors in each of its countries."""
    return {country: store.lookup([app.id] + app.competitors, country) for country in app.countries}


def record_ratings(database, found):
    """Today's ratings per country, the app's and competitors', from lookups() (no extra call)."""
    for country, results in found.items():
        for result in results:
            history.save_ratings(database, result["trackId"], reviews.ratings(result, country))


def record_listings(database, store, app):
    """Today's listings into the history, kept only where they changed: what the public App Store shows for
    the app and its competitors per country (name, version), and the app's live texts per locale from App
    Store Connect when its account has a key there (name, subtitle, keywords: keywords aren't public)."""
    report = {"changed": [], "errors": []}
    found = lookups(store, app)
    for country, results in found.items():
        for result in results:
            scope = f"store:{country}"
            if history.save_listing(database, result["trackId"], scope,
                                    {"name": result.get("trackName"), "version": result.get("version")}):
                report["changed"].append(f"{result['trackId']} {scope}")
    record_ratings(database, found)
    database.commit()
    developer = config.key(app, "developer")
    if developer:
        try:
            live = asc.Connect(developer).listing(app.id, "live")
            history.save_primary_locale(database, app.id, live["primaryLocale"])
            for locale, fields in live["locales"].items():
                if history.save_listing(database, app.id, locale, {**fields, "version": live["version"]}):
                    report["changed"].append(f"{app.id} {locale}")
            database.commit()
        except RuntimeError as error:
            report["errors"].append(f"App Store Connect: {error}")
    else:
        report["errors"].append("no App Store Connect key: keywords and subtitle aren't recorded")
    return report


def record_reviews(database, app, pages=1):
    """New reviews into the history: the app's from App Store Connect, every territory; competitors' from the
    public feed, in the app's countries (`pages` of 50, newest first). Returns counts and errors."""
    report = {"new": 0, "errors": []}
    key = config.key(app, "developer", "sales_and_reports")  # any key that reads
    if key:
        try:
            report["new"] += history.save_reviews(database, app.id, reviews.own(asc.Connect(key), app.id))
            database.commit()
        except RuntimeError as error:
            report["errors"].append(f"App Store Connect: {error}")
    else:
        report["errors"].append("no App Store Connect key: the app's own reviews aren't read")
    for competitor in app.competitors:
        for country in app.countries:
            try:
                report["new"] += history.save_reviews(database, competitor, reviews.public(competitor, country, pages))
                database.commit()
            except RuntimeError as error:
                report["errors"].append(f"{competitor} {country}: {error}")
    return report


def cmd_reviews(args):
    """Ratings per country (the app and its competitors, latest day recorded) and the latest reviews."""
    app = config.app(args.app)
    database = history.connect()
    read = None if args.offline else record_reviews(database, app, pages=args.pages)
    if not args.offline:
        # Today's ratings too, so a first run has something to show before tomorrow's track.
        record_ratings(database, lookups(appstore.Store(), app))
        database.commit()
    ids = [app.id] + app.competitors
    names = {app.id: app.name, **competitor_names(app.competitors)}
    latest = {(row["app_id"], row["country"]): row for row in history.ratings_history(database, ids)}
    rows = sorted(({"country": r["country"], "app": names.get(r["app_id"], str(r["app_id"])), "ratings": r["count"],
                    "average": r["average"], "day": r["day"]} for r in latest.values()),
                  key=lambda r: (r["country"], -r["ratings"]))
    found = history.reviews_list(database, [app.id] if args.unanswered else ids, args.days, args.country)
    if args.unanswered:
        found = [r for r in found if not r["answered"]]
    listed = [{"day": r["day"], "country": r["country"], "app": names.get(r["app_id"], str(r["app_id"])),
               "rating": r["rating"], "title": r["title"], "body": r["body"], "id": r["review_id"],
               "answered": r["answered"]} for r in found]
    if args.json:
        print(json.dumps({"read": read, "ratings": rows, "reviews": listed}, indent=2, ensure_ascii=False))
        return
    table(rows, ["country", "app", "ratings", "average", "day"])
    print()
    if not listed:
        print(f"No {'unanswered ' if args.unanswered else ''}reviews in the last {args.days} days.")
    for r in listed[:args.limit]:
        stars = "★" * (r["rating"] or 0) + "☆" * (5 - (r["rating"] or 0))
        # The app's own reviews carry their id (for asco reply) and whether they're answered.
        mark = f"  [{r['id']}{', answered' if r['answered'] else ''}]" if r["id"].startswith("asc:") else ""
        print(f"{r['day']} {r['country']} {r['app']} {stars} {r['title']}{mark}\n  {' '.join((r['body'] or '').split())[:300]}")
    if read and read["errors"]:
        print("\n" + "\n".join(read["errors"]))


def cmd_crashes(args):
    """What breaks on people's devices (asco/crashes.py): TestFlight feedback and diagnostics from App Store
    Connect, App Store crashes from Xcode's Organizer, and App Store crash counts per version from the history."""
    app = config.app(args.app)
    key = config.key(app, "developer", "sales_and_reports")  # any key that reads
    client = asc.Connect(key) if key else None
    if client:
        bundle = client.get(f"v1/apps/{app.id}", {"fields[apps]": "bundleId"})["data"]["attributes"].get("bundleId")
    else:
        bundle = next((r.get("bundleId") for r in appstore.Store().lookup([app.id], app.countries[0])), None)
    result = crashes.report(client, app.id, bundle, args.days, root=args.organizer)
    result["app"] = app.name
    result["app_store_counts"] = history.crash_counts(history.connect(), app.id, args.days)
    if not client:
        result["note"] = "No App Store Connect key: TestFlight feedback and diagnostics aren't read."
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print(f"# {app.name}: the last {args.days} days" + (f"; latest build {result['latest_build']}, on the App Store "
          f"{result['app_store_build'] or '–'}" if client else ""))
    store = result["organizer"]
    print("\nCrashes (TestFlight feedback, and the App Store and TestFlight logs Xcode's Organizer downloaded)")
    table([{**c, "builds": ", ".join(c["builds"]), "signature": c["signature"][:90]} for c in result["crashes"]],
          ["key", "count", "channel", "builds", "signature"])
    if not store["found"]:
        print("(no App Store crashes on this Mac: open Xcode → Window → Organizer → Crashes and pick the app)")
    elif store["stale"]:
        print(f"(the Organizer last downloaded crashes {store['age_days']} days ago: open Xcode → Window → Organizer → "
              "Crashes on the app to refresh)")
    if client:
        print("\nDiagnostics (hangs, launches, disk writes) on the latest builds")
        table([{**d, "builds": ", ".join(d["builds"]), "signature": d["signature"][:90]} for d in result["diagnostics"]],
              ["key", "kind", "weight", "builds", "signature"])
    if store["points"]:
        print("\nThe Organizer's counts per crash point (every crash, not only the logs it downloaded)")
        table([{**p, "keys": ", ".join(p["keys"]), "versions": ", ".join(p["versions"]), "name": p["organizer_name"][:60]}
               for p in store["points"]],
              ["keys", "platform", "crashes_14d", "crashes_365d", "devices_365d", "versions", "name"])
    totals = {}
    for row in result["app_store_counts"]:
        entry = totals.setdefault(row["version"], {"version": row["version"], "crashes": 0, "days": 0})
        entry["crashes"] += row["crashes"]
        entry["days"] += 1
    print("\nApp Store crashes per version (Analytics)")
    table(list(totals.values()), ["version", "crashes", "days"])
    if result.get("note"):
        print(f"\n{result['note']}")


def cmd_reply(args):
    """Answer one of the app's reviews: a dry run, then --apply with the App Manager key (Touch ID)."""
    app = config.app(args.app)
    text = sys.stdin.read() if args.text == "-" else args.text
    if not args.apply:
        result = reviews.reply(None, args.review, text)
        print(f"Would answer {result['review']} ({len(result['text'])} characters):\n\n{result['text']}\n\n"
              "Run again with --apply to send it (App Manager key, Touch ID). It replaces any earlier answer.")
        return
    client = listing_client(app, allow=asc.REVIEW_RESPONSES)
    result = reviews.reply(client, args.review, text, apply=True)
    database = history.connect()
    history.save_response(database, result["review"], datetime.date.today().isoformat(), result["state"] or "PENDING_PUBLISH")
    database.commit()
    print(f"Answer sent to {result['review']} ({result['state'] or 'pending'}): Apple publishes it after a check.")


def when(build):
    """A build's upload time as App Store Connect gives it (its own zone), to the minute."""
    return build["uploaded"][:16].replace("T", " ")


def cmd_testflight(args):
    """TestFlight builds, their What to Test and their groups (asco/testflight.py): reads with the read key, and
    notes and send write with the App Manager key (Touch ID) only with --apply."""
    app = config.app(args.app)
    reader = listing_client(app)
    if args.action == "groups":
        found = testflight.groups(reader, app.id)
        rows = [{**g, "internal": "yes" if g["internal"] else "", "all_builds": "yes" if g["all_builds"] else ""}
                for g in found]
        return output(args, found, rows, ["name", "internal", "all_builds", "public_link"])
    found = testflight.builds(reader, app.id, args.limit)
    if args.action == "builds":
        rows = [{**b, "notes": ",".join(sorted(b["notes"])) or "-", "groups": ", ".join(b["groups"]), "uploaded": when(b),
                 "processing": "EXPIRED" if b["expired"] else b["processing"]} for b in found]
        return output(args, found, rows, ["version", "build", "uploaded", "processing", "internal", "external", "notes",
                                          "groups"])
    build = testflight.find(found, args.build, args.version)
    if args.action == "show":
        # The build before it, so What to Test can say what changed since.
        earlier = [b for b in found if b["uploaded"] < build["uploaded"]]
        data = {**build, "previous": earlier[0] if earlier else None, "review_page": app.testflight}
        if args.json:
            return output(args, data)
        print(f"{build['version']} ({build['build']}), uploaded {when(build)}: {build['processing']}"
              f"{', expired' if build['expired'] else ''}\n  internal {build['internal'] or '-'}, external "
              f"{build['external'] or '-'}{', Beta App Review ' + build['review'] if build['review'] else ''}\n"
              f"  groups: {', '.join(build['groups']) or '(none)'}")
        if earlier:
            print(f"  previous: {earlier[0]['version']} ({earlier[0]['build']}), uploaded {when(earlier[0])}")
        for locale, text in sorted(build["notes"].items()) or [("", None)]:
            print(f"\nWhat to Test {locale}:\n{text or '(empty)'}" if locale else "\nNo What to Test yet.")
        return
    if args.action == "notes":
        if args.text is None:
            raise RuntimeError("usage: asco testflight notes <app> <build> <text | -> [--locale it] [--apply]")
        text = sys.stdin.read() if args.text == "-" else args.text
        locales = split_list(args.locale)
        if not locales:
            # One text in one language: with more than one locale to choose from, the person says which.
            candidates = sorted(build["notes"]) or testflight.beta_locales(reader, app.id)
            if len(candidates) > 1:
                raise RuntimeError(f"the build's What to Test is in {', '.join(candidates)}: say which with --locale "
                                   "(one text per language)")
            locales = candidates
        client = listing_client(app, allow=asc.BETA_NOTES) if args.apply else None
        plan = testflight.notes(client, build, text, locales, apply=args.apply)
        print(f"{build['version']} ({build['build']}): What to Test"
              + ("" if args.apply else ", dry run: nothing changes without --apply"))
        for change in plan:
            print(f"  {change['locale']}: {change['action']}" + ("" if change["action"] == "same" else
                  f"\n{change['after']}" if not change["before"] else f"\n  before: {listing.short(change['before'])}\n{change['after']}"))
        if args.apply:
            print("Set. Testers see it in the TestFlight app.")
        return
    # send
    names = split_list(args.group)
    if not names:
        raise RuntimeError("usage: asco testflight send <app> <build> --group \"Name\"[,\"Other\"] [--apply]")
    every_group = testflight.groups(reader, app.id)
    plan = testflight.send(None, build, every_group, names)
    print(f"{build['version']} ({build['build']}) to testers" + ("" if args.apply else ", dry run: nothing changes without --apply"))
    for group in plan["add"]:
        print(f"  add to {group['name']} ({'internal' if group['internal'] else 'external'})")
    for group, why in plan["skip"]:
        print(f"  {group['name']}: {why}")
    if plan["review"]:
        print("  submit for Beta App Review: external testers get it once Apple approves it (usually within a day)")
    for warning in plan["warnings"]:
        print(f"warning: {warning}")
    if not args.apply or not plan["add"]:
        return
    testflight.send(listing_client(app, allow=asc.BETA_GROUPS), build, every_group, names, apply=True)
    print("Sent." + (" Submitted for Beta App Review." if plan["review"] else ""))


def record_demand(database, app, days=7):
    """Autocomplete estimates (asco/hints.py) for the app's terms with no Apple popularity in the latest week,
    unless one was recorded in the last `days`."""
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    known = history.demand(database)
    popular = {(r["term"], r["country"]) for r in history.popularity(
        database, app.terms()) if r["popularity"]}
    read = 0
    for country in app.countries:
        if country not in hints.STOREFRONTS:
            continue
        for term in {t.lower() for t in app.keywords(country)}:
            key = (term, country)
            if key in popular or known.get(key, {}).get("day", "") >= since:
                continue
            found = hints.reach(term, country)
            history.save_demand(database, term, country, found, hints.estimate(term, found))
            database.commit()
            read += 1
    return {"read": read}


def cmd_demand(args):
    """Autocomplete demand estimates for terms in one or more countries (asco/hints.py), saved to the history."""
    database, rows = history.connect(), []
    for country in split_list(args.country, upper=True):
        for term in args.terms:
            found = hints.reach(term, country)
            estimate = hints.estimate(term, found)
            history.save_demand(database, term, country, found, estimate)
            database.commit()
            rows.append({"country": country, "term": term.lower(), "estimate": estimate,
                         "prefix": found["prefix"] if found else "–", "position": found["position"] if found else "–"})
    database.commit()
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    table(rows, ["country", "term", "estimate", "prefix", "position"])
    print("\nestimate: 0–100 from the App Store's autocomplete (letters typed before it's suggested, and its place). "
          "Not Apple's popularity: compare terms with each other, not with that scale.")


def cmd_locales(args):
    """Per country, the languages its App Store searches and which the app fills (asco/locales.py)."""
    app = config.app(args.app)
    database = history.connect()
    latest, primary = history.filled(database, app.id), history.primary_locale(database, app.id)
    if not latest:
        raise RuntimeError(f"no listing recorded for {app.name}: run asco track {args.app} (it needs an App Store Connect key)")
    countries = split_list(args.country, upper=True) or app.countries
    plans = [locales.plan(c, latest, primary) for c in countries]
    if args.json:
        print(json.dumps({"filled": sorted(latest), "primary": primary, "countries": plans}, indent=2, ensure_ascii=False))
        return
    print(f"{app.name} fills: {', '.join(sorted(latest))}" + (f" (primary {primary})" if primary else "") + "\n")
    for p in plans:
        print(p["country"])
        for row in p["locales"]:
            # A language filled for one country also shows wherever else it's default or additional.
            elsewhere = len(locales.storefronts_of(row["locale"])) - 1
            print(f"  {row['locale']:8} {row['role']:10} " + (f"filled, {row['words']} words" if row["filled"] else
                  f"empty: 160 more characters this country searches (and {elsewhere} other countries show it)"))
        if p["instead"]:
            print(f"  {p['instead']} is shown in place of the empty default language: filling that one would replace it")
        if p["repeated"]:
            print(f"  repeated across its languages (indexed once): {', '.join(p['repeated'])}")
    print("\nAn empty additional language is room, not a duty: fill it with words that fit the app and that "
          "people there type, in that language or the country's own (asco keywords suggest).")


def track_app(database, store, app, entry, args, searches):
    """`asco track` for one app, into `entry`: ranks, listings, reviews, sales and Analytics, popularity, demand.
    `searches` is the run's: apps that share a term in a country share its search."""
    for country in app.countries:
        for term in app.keywords(country):
            key = (term.lower(), country)
            if key not in searches:
                searches[key] = store.search(term, country)
            ranking = store.rank(app.id, term, country, searches[key])
            history.save_rank(database, app.id, ranking)
            entry["ranks"].append(ranking)
            # The same search already holds the competitors' places: kept for comparison, at no cost.
            for competitor in app.competitors:
                history.save_rank(database, competitor, store.rank(competitor, term, country, searches[key]))
            database.commit()  # before the next search: never hold the history across a network call
    entry["listing"] = record_listings(database, store, app)
    entry["reviews"] = record_reviews(database, app, pages=1)
    if config.key(app, "sales_and_reports"):
        # The last 3 days: a report comes out the day after, and a morning missed is caught up.
        try:
            entry["sales"] = {"rows": len(record_sales(database, app, 3))}
        except RuntimeError as error:
            entry["sales"] = {"error": str(error)}
        # Reading the Analytics reports daily also keeps Apple from stopping them for inactivity.
        try:
            entry["analytics"] = record_analytics(database, app)
        except RuntimeError as error:
            entry["analytics"] = {"error": str(error)}
    if not args.no_popularity:
        try:
            client = ads.Ads(config.ads_account_for(app, args.account))
            terms = app.terms()
            rows = client.popularity(app.countries, terms=terms) if terms else []
            for row in rows:
                history.save_popularity(database, row, "WEEKLY_SUN_SAT")
            entry["popularity"] = {"rows": len(rows)}
        except RuntimeError as error:
            entry["popularity"] = {"error": str(error)}
        # Terms Apple doesn't list get the autocomplete's estimate instead, once a week (a few requests each).
        try:
            entry["demand"] = record_demand(database, app)
        except RuntimeError as error:
            entry["demand"] = {"error": str(error)}


def selected_apps(args):
    """The app named, or with --all every app in apps.toml."""
    if args.all:
        return list(config.apps().values())
    if not args.app:
        raise RuntimeError("Name an app, or --all")
    return [config.app(args.app)]


def cmd_track(args):
    database, store, report, searches = history.connect(), appstore.Store(), [], {}
    for app in selected_apps(args):
        entry = {"app": app.name, "ranks": [], "popularity": None}
        try:
            track_app(database, store, app, entry, args, searches)
        except RuntimeError as error:
            # One app's failure (the App Store down for a search) doesn't cost the others their day.
            entry["error"] = str(error)
        database.commit()
        report.append(entry)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for entry in report:
            print(f"# {entry['app']}, {history.now()}")
            if "error" in entry:
                print(f"error: {entry['error']}")
            table(entry["ranks"], ["country", "term", "rank", "of"])
            print(f"listing: {entry.get('listing')}")
            print(f"reviews: {entry.get('reviews')}")
            if "sales" in entry:
                print(f"sales: {entry['sales']}")
            if "analytics" in entry:
                print(f"analytics: {entry['analytics']}")
            print(f"popularity: {entry['popularity']}")
            print(f"demand: {entry.get('demand')}\n")
    return 1 if any("error" in entry for entry in report) else 0


def reach(database, app):
    """scope → the app's countries a listing scope reaches (asco/locales.py), from the app's languages."""
    filled, primary = history.filled(database, app.id), history.primary_locale(database, app.id)
    return lambda scope: locales.reached(scope, app.countries, filled, primary)


def located(changes, countries):
    """Each of impact.changes() once per country of the app it reaches (`countries`: reach()'s)."""
    return [{**c, "country": country} for c in changes for country in countries(c["scope"])]


def app_changes(database, app, ids):
    """impact.changes() of the listings of `ids` (the app, competitors), once per country of the app each reaches."""
    countries = reach(database, app)
    return located([c for app_id in ids for c in impact.changes(history.listings(database, app_id))], countries)


def listing_rows(database, app, titles):
    """Where each listing's history starts ("start") and every change after it ("change"), per country: a dashboard
    lists both, and draws only changes. Never empty once `track` has run, which dashboards need."""
    rows, countries = [], reach(database, app)
    for app_id in [app.id] + app.competitors:
        snapshots = history.listings(database, app_id)
        for scope in sorted({s["scope"] for s in snapshots}):
            first = next(s for s in snapshots if s["scope"] == scope)
            for country in countries(scope):
                rows.append({"kind": "start", "day": first["first_seen"], "app": titles.get(app_id), "self": app_id == app.id,
                             "scope": scope, "country": country,
                             "what": "history starts: " + "; ".join(f"{f} {first[f]}" for f in history.LISTING_FIELDS if first[f]),
                             "added": "", "removed": ""})
        for c in located(impact.changes(snapshots), countries):
            rows.append({"kind": "change", "day": c["day"], "app": titles.get(app_id), "self": app_id == app.id,
                         "scope": c["scope"], "country": c["country"],
                         "what": "; ".join(f"{f}: {v['before'] or '–'} → {v['after'] or '–'}" for f, v in c["fields"].items()),
                         "added": ", ".join(c["added"]), "removed": ", ".join(c["removed"])})
    return sorted(rows, key=lambda r: (r["day"], r["app"] or "", r["scope"], r["country"]))


def cmd_export(args):
    """Everything recorded for an app, as one JSON document: what a dashboard or an agent reads."""
    app = config.app(args.app)
    database = history.connect()
    ids = [app.id] + app.competitors
    names = {}
    if not args.offline:
        for result in appstore.Store().lookup(ids, app.countries[0]):
            names[result["trackId"]] = result.get("trackName")
    ranks = []
    for app_id in ids:
        for row in history.ranks(database, app_id, days=args.days):
            ranks.append({"appId": app_id, **row})
    terms = app.terms()
    data = {
        "generatedAt": history.now(),
        "app": {"name": app.name, "id": app.id, "title": names.get(app.id), "countries": app.countries,
                "keywords": {c: app.keywords(c) for c in app.countries}},
        "competitors": [{"id": i, "title": names.get(i)} for i in app.competitors],
        "ranks": ranks,
        "popularity": history.popularity(database, terms),
    }
    if args.rows:
        # Two flat tables, one row object each, the shape dashboards load: ranks named by app, popularity
        # by term. Written as ranks.json and popularity.json in the folder given.
        titles = {app.id: data["app"]["title"] or app.name, **{c["id"]: c["title"] or str(c["id"]) for c in data["competitors"]}}
        tables = {
            "ranks": [{"app": titles.get(r["appId"]), "appId": r["appId"], "self": r["appId"] == app.id,
                       "term": r["term"], "country": r["country"], "day": r["day"], "rank": r["rank"],
                       "depth": r["depth"]} for r in ranks],
            "popularity": [{"term": p["term"], "country": p["country"], "genre": p["genre"], "week": p["period"],
                            "popularity": p["popularity"], "tier": p["tier"], "rankInGenre": p["rank_in_genre"]}
                           for p in data["popularity"]],
            # The autocomplete's estimate for the app's terms Apple doesn't list (asco/hints.py): its own scale.
            "demand": [{"term": term, "country": country, "day": d["day"], "estimate": d["estimate"],
                        "prefix": d["prefix"], "position": d["position"]}
                       for (term, country), d in sorted(history.demand(database).items())
                       if term in {t.lower() for t in app.keywords(country)}],
            # The visibility score per country and day (asco/impact.py), and every listing change, the app's and
            # its competitors'.
            "visibility": impact.scores([r for r in ranks if r["appId"] == app.id], data["popularity"]),
            "changes": listing_rows(database, app, titles),
            # What people did on the App Store (Analytics) and what they got (Sales and Trends), per day.
            "sales": history.sales(database, app.id),
            "engagement": engagement_by_country(database, app.id),
            "sources": history.engagement(database, app.id, by="source"),
            # Downloads per day and source (new apart from pre-orders fulfilled at release), and the campaigns.
            "downloads": history.acquisition(database, app.id, "downloads", by="source"),
            "campaigns": campaign_rows(database, app.id),
            # Ratings per country and day, and the last 180 days of reviews (no nicknames: never stored).
            "ratings": [{"day": r["day"], "country": r["country"], "app": titles.get(r["app_id"], str(r["app_id"])),
                         "self": r["app_id"] == app.id, "count": r["count"], "average": r["average"]}
                        for r in history.ratings_history(database, [app.id] + app.competitors)],
            "reviews": [{"id": r["review_id"], "day": r["day"], "country": r["country"],
                         "app": titles.get(r["app_id"], str(r["app_id"])), "self": r["app_id"] == app.id,
                         "rating": r["rating"], "title": r["title"], "body": r["body"], "answered": r["answered"] or ""}
                        for r in history.reviews_list(database, [app.id] + app.competitors, days=180)],
            # What the last week's data suggests (asco/report.py), with the period it read.
            "actions": weekly_actions(database, app),
        }
        folder = os.path.expanduser(args.rows)
        os.makedirs(folder, exist_ok=True)
        # A dashboard can't load a file without rows: an empty table (no sales yet, no reports key) isn't written.
        for name, rows in tables.items():
            path = os.path.join(folder, f"{name}.json")
            if rows:
                with open(path, "w") as file:
                    json.dump(rows, file, ensure_ascii=False)
            elif os.path.exists(path):
                os.remove(path)
        print(f"{folder}: " + ", ".join(f"{name}.json ({len(rows)} rows)" if rows else f"no {name}"
                                        for name, rows in tables.items()))
        return
    text = json.dumps(data, indent=1, ensure_ascii=False)
    if args.out:
        with open(os.path.expanduser(args.out), "w") as file:
            file.write(text + "\n")
        print(f"{args.out}: {len(ranks)} ranks, {len(data['popularity'])} popularity rows")
    else:
        print(text)


def cmd_schedule(args):
    if args.action == "install":
        hour, _, minute = args.at.partition(":")
        if not (hour.isdigit() and minute.isdigit() and int(hour) < 24 and int(minute) < 60):
            raise RuntimeError(f"--at {args.at}: expected HH:MM")
        schedule.install(int(hour), int(minute))
    elif args.action == "remove":
        schedule.remove()
    print(json.dumps(schedule.status(), indent=2, ensure_ascii=False))


def record_sales(database, app, days):
    """Reads the last `days` days of pre-order and sales reports into the history; returns the rows."""
    account = config.require(app, "sales_and_reports")
    read = [(datetime.date.today() - datetime.timedelta(days=back)).isoformat() for back in range(1, days + 1)]
    rows = sales.fetch(asc.Connect(account), account["vendor_number"], app.id, days)
    history.save_sales(database, app.id, rows, read)
    database.commit()
    return rows


def cmd_sales(args):
    """Pre-orders and downloads per day, from Sales and Trends (asco/sales.py), read into the history first."""
    app = config.app(args.app)
    database = history.connect()
    if not args.offline:
        record_sales(database, app, args.days)
    rows = history.sales(database, app.id, args.days + 1)
    totals = {}
    for row in rows:
        total = totals.setdefault(row["kind"], {"units": 0, "cancelled": 0, "countries": {}})
        total["units"] += row["units"]
        total["cancelled"] += row["cancelled"]
        total["countries"][row["country"]] = total["countries"].get(row["country"], 0) + row["units"]
    if args.json:
        print(json.dumps({"rows": rows, "totals": totals}, indent=2, ensure_ascii=False))
        return
    if not rows:
        print(f"No pre-orders or downloads in the last {args.days} days (today's report comes out tomorrow).")
        return
    table(rows, ["day", "kind", "country", "device", "units", "cancelled"])
    print()
    for kind, total in totals.items():
        by_country = ", ".join(f"{c} {n}" for c, n in sorted(total["countries"].items(), key=lambda kv: -kv[1]))
        print(f"{kind}: {total['units']}" + (f" ({total['cancelled']} cancelled)" if total["cancelled"] else "")
              + f" — {by_country}")


def record_analytics(database, app):
    """Downloads every Analytics report instance not read yet into the history. Returns a summary."""
    client = asc.Connect(config.require(app, "sales_and_reports"))
    found = analytics.requests(client, app.id)
    if not found:
        raise RuntimeError(f"Analytics reports aren't switched on for {app.name}: asco reports request {app.name} "
                           "with a temporary Admin key")
    summary = {"newInstances": 0, "rows": 0, "waiting": [], "stopped": []}

    def read(report_id, parse, save):
        """Every instance of a report not read yet, once: its rows parsed and saved, committed one by one."""
        for instance in analytics.instances(client, report_id):
            if history.instance_read(database, app.id, instance["id"]):
                continue
            rows = [row for url in analytics.segment_urls(client, instance["id"])
                    for row in parse(app.id, analytics.download(url))]
            save(instance, rows)
            database.commit()
            summary["newInstances"] += 1
            summary["rows"] += len(rows)

    for item in found:
        access = item["accessType"]
        if item["stopped"]:
            summary["stopped"].append(access)
        engagement, others = analytics.reports(client, item["id"])
        if not engagement:
            summary["waiting"].append(access)  # Apple makes the first report 1–2 days after the request
            continue
        read(engagement, analytics.rows_for, lambda instance, rows: history.save_instance(database, app.id, instance, access, rows))
        # App Store crashes per version; downloads and the detailed reports (where people came from). Each once per
        # instance.
        if "crashes" in others:
            read(others.pop("crashes"), analytics.crash_rows,
                 lambda instance, rows: history.save_crash_counts(database, app.id, instance, access, rows))
        # What people do after the download: sessions, installs and deletions.
        for name, parse in (("sessions", analytics.session_rows), ("installs", analytics.install_rows)):
            if name in others:
                read(others.pop(name), parse, lambda instance, rows, name=name: history.save_usage(
                    database, app.id, instance, access, name, rows))
        for name, report_id in others.items():
            read(report_id, analytics.acquisition_rows,
                 lambda instance, rows, name=name: history.save_acquisition(database, app.id, instance, access, name, rows))
    return summary


def cmd_analytics(args):
    """Impressions, product page views and Get taps per day, from Analytics reports, read into the history."""
    app = config.app(args.app)
    database = history.connect()
    summary = None if args.offline else record_analytics(database, app)
    rows = analytics_rows(database, app.id, args.days, args.by)
    if args.json:
        print(json.dumps({"read": summary, "rows": rows}, indent=2, ensure_ascii=False))
        return
    if summary and summary["waiting"]:
        print(f"Apple hasn't made the first report yet for: {', '.join(summary['waiting'])} (1–2 days after the request).")
    if summary and summary["stopped"]:
        print(f"Stopped by Apple for inactivity: {', '.join(summary['stopped'])}. Switch it on again with "
              f"asco reports request {app.name} (a temporary Admin key).")
    if not rows:
        print("No impressions recorded yet.")
        return
    table(rows, ["day"] + ([args.by] if args.by else []) + ["impressions", "page_views", "get_taps", "downloads",
                                                         "preorders", "restores"])
    print("\ndownloads: first-time, not fulfilling a pre-order; preorders: pre-orders fulfilled at release (counted "
          "once, when they were made). Apple dates them in US Pacific time." +
          (" Apple leaves out rows under five people here: only the big sources show." if args.by in DETAILED else ""))


def cmd_usage(args):
    """Who opens the app after downloading it: active devices, sessions, installs and deletions per day, or use by
    how long ago the app was downloaded."""
    app = config.app(args.app)
    database = history.connect()
    summary = None if args.offline else record_analytics(database, app)
    if args.retention:
        rows = history.retention(database, app.id, args.days, args.by)
        for row in rows:
            row["seconds_per_session"] = round(row["seconds"] / row["sessions"]) if row["sessions"] else None
        columns = ([args.by] if args.by else []) + ["age", "device_days", "sessions", "seconds_per_session"]
    else:
        rows = history.usage(database, app.id, args.days, args.by)
        for row in rows:
            row["seconds_per_session"] = round(row["seconds"] / row["sessions"]) if row["sessions"] else None
        columns = ["day"] + ([args.by] if args.by else []) + ["active_devices", "sessions", "seconds_per_session",
                                                              "installs", "deletions"]
    if args.json:
        print(json.dumps({"read": summary, "rows": rows}, indent=2, ensure_ascii=False))
        return
    if not rows:
        print("No sessions recorded yet: Apple makes the first usage reports a few days after they're switched on.")
        return
    table(rows, columns)
    print("\nOnly devices whose owner shares analytics with developers (a part of all devices), and Apple leaves out "
          "small rows: read these as a floor and compare them with each other. "
          + ("A device-day is one device on one day; age is the time since the download."
             if args.retention else "Sum sessions over days, never devices: the same device counts again each day."))


# What `--by` reads from: the detailed reports know the referring app or site and the campaign.
DETAILED = {"referrer": "source_info", "campaign": "campaign"}


def analytics_rows(database, app_id, days, by=None):
    """Engagement and downloads per day (and per `by`), joined: impressions, page views, Get taps, new downloads,
    fulfilled pre-orders, restores."""
    if by in DETAILED:
        column = DETAILED[by]
        seen = history.acquisition(database, app_id, "engagement_detailed", days, column)
        got = history.acquisition(database, app_id, "downloads_detailed", days, column)
    else:
        column = by
        seen = history.engagement(database, app_id, days, by)
        got = history.acquisition(database, app_id, "downloads", days, by if by in ("source", "territory", "device") else None)
    key = lambda r: (r["day"], r.get(column) if column else None)
    blank = lambda r: {"day": r["day"], **({by: r.get(column)} if by else {}), "impressions": 0, "page_views": 0,
                       "get_taps": 0, "downloads": 0, "preorders": 0, "restores": 0}
    out = {}
    for r in seen:
        out[key(r)] = {**blank(r), "impressions": r["impressions"], "page_views": r["page_views"], "get_taps": r["get_taps"]}
    for r in got if by != "page" else []:  # downloads have no page type to split by
        entry = out.setdefault(key(r), blank(r))
        entry.update(downloads=r["new"], preorders=r["preorders"], restores=r["restores"])
    return [out[k] for k in sorted(out, key=lambda k: (k[0], str(k[1])))]


def cmd_reports(args):
    """asco reports request <app>: switches on Analytics reports with a temporary Admin key, used here once and
    never stored; asco reports status <app>: the app's requests, with the Sales and Reports key."""
    app = config.app(args.app)
    if args.action == "status":
        rows = analytics.requests(asc.Connect(config.require(app, "sales_and_reports")), app.id)
        output(args, rows, rows, ["accessType", "stopped", "id"])
        return
    if not (args.key_id and args.issuer_id and args.p8):
        raise RuntimeError("usage: asco reports request <app> --key-id … --issuer-id … --p8 <Admin key's .p8>")
    p8 = os.path.expanduser(args.p8)
    if not os.path.exists(p8):
        raise RuntimeError(f"{p8} doesn't exist")
    # Signed straight from the file (keys.sign's file case), kept nowhere; the client sends this key nothing
    # but GETs and the one POST that creates report requests.
    client = asc.Connect({"key_id": args.key_id, "issuer_id": args.issuer_id, "private_key": p8},
                         allow=asc.ANALYTICS_REQUESTS)
    for access, outcome in analytics.request(client, app.id):
        print(f"{access}: {outcome}")
    if args.delete_p8:
        os.remove(p8)
        print(f"Deleted {p8}.")
    print("Done with the Admin key: revoke it now (App Store Connect → Users and Access → Integrations).\n"
          f"Apple makes the first report in 1–2 days; then asco analytics {app.name} (and every morning's track) reads it.")


def engagement_by_country(database, app_id):
    """history.engagement per territory, as "country" like every other table."""
    return [{**{k: v for k, v in r.items() if k != "territory"}, "country": r["territory"]}
            for r in history.engagement(database, app_id, by="territory")]


def report_data(database, app, days):
    """asco report's inputs, read from the history."""
    terms = app.terms()
    popularity = history.popularity(database, terms)
    all_ranks = history.ranks(database, app.id, days=None)
    since = (datetime.date.today() - datetime.timedelta(days=28)).isoformat()
    recent_changes = [c for c in app_changes(database, app, [app.id]) if c["day"] >= since]
    return {
        "by_source": history.engagement(database, app.id, by="source"),
        "by_country": engagement_by_country(database, app.id),
        "sales": history.sales(database, app.id),
        "ranks": all_ranks,
        "popularity": popularity,
        "ratings": history.ratings_history(database, [app.id]),
        "reviews": history.reviews_list(database, [app.id]),
        "demand": history.demand(database),
        "last_change": impact.impact(recent_changes[-1], all_ranks, popularity) if recent_changes else None,
        "downloads": history.acquisition(database, app.id, "downloads", by="source"),
        "campaigns": campaign_rows(database, app.id),
    }


def campaign_rows(database, app_id, days=None):
    """Per day and campaign: page views and new downloads, from the detailed reports."""
    rows = analytics_rows(database, app_id, days, "campaign")
    return [{"day": r["day"], "campaign": r["campaign"], "page_views": r["page_views"], "downloads": r["downloads"]}
            for r in rows if r["campaign"]]


def weekly_actions(database, app):
    result = report.build(7, **report_data(database, app, 7), thresholds=app.report)
    period = result["period"]
    rows = [{"priority": a["priority"], "kind": a["kind"], "text": a["text"],
             "from": period["from"], "to": period["to"]} for a in result["actions"]]
    # No action is news too, and a dashboard can't load an empty file: one row says so.
    return rows or [{"priority": 9, "kind": "none", "text": "No action stands out this week.",
                     "from": period["from"], "to": period["to"]}]


def pct(value):
    return "–" if value is None else f"{value:.0%}"


def cmd_report(args):
    """What changed over the last days against the days before, and what to do (asco/report.py)."""
    app = config.app(args.app)
    result = report.build(args.days, **report_data(history.connect(), app, args.days), thresholds=app.report)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    period = result["period"]
    print(f"# {app.name}: {period['from']} → {period['to']} (against {period['before'][0]} → {period['before'][1]}; "
          f"ranks up to {period['ranksTo']})\n")
    now, before, delta = result["funnel"]["now"], result["funnel"]["before"], result["funnel"]["change"]
    rows = [{"step": label, "now": now[key], "before": before[key], "change": pct(delta[key])}
            for key, label in (("impressions", "impressions"), ("page_views", "page views"), ("get_taps", "Get taps"),
                               ("acquired", "new pre-orders + downloads"))]
    table(rows, ["step", "now", "before", "change"])
    print(f"\npage views per impression {pct(now['view_rate'])}, Get taps per page view {pct(now['tap_rate'])}, "
          f"got per page view {pct(now['conversion'])}")
    if result.get("note"):
        print(result["note"])
    if result["sources"]:
        print()
        table([{**s, "view_rate": pct(s["view_rate"])} for s in result["sources"]],
              ["source", "impressions", "page_views", "view_rate", "get_taps", "downloads"])
    if result.get("campaigns"):
        print("\ncampaigns (ct=, only those over Apple's five-people floor): " + ", ".join(
            f"{c['campaign']} {c['page_views']} page views, {c['downloads']} downloads" for c in result["campaigns"]))
    if result["countries"]:
        print()
        table(result["countries"], ["country", "impressions", "page_views", "get_taps", "acquired"])
    terms = result["terms"]
    for key, label in (("entered", "entered the results"), ("left", "left the results")):
        if terms[key]:
            print(f"\n{label}: " + ", ".join(f"{t['term']} ({t['country']} {t['to'] or '–'})" for t in terms[key]))
    if terms["moved"]:
        print("moved: " + ", ".join(f"{t['term']} ({t['country']} {t['from']}→{t['to']})" for t in terms["moved"]))
    if result["ratings"]:
        print("\nratings: " + ", ".join(f"{r['country']} {r['count']}" + (f" ★{r['average']}" if r["count"] else "")
                                       for r in result["ratings"]))
    print(f"reviews in the period: {result['reviews']['new']}" +
          (f", average {result['reviews']['average']}" if result["reviews"]["average"] else ""))
    if result.get("listing"):
        change_seen = result["listing"]
        print(f"\nlast listing change {change_seen['day']} ({change_seen['scope']}): added {', '.join(change_seen['added'] or []) or '–'}, "
              f"removed {', '.join(change_seen['removed'] or []) or '–'}; visibility {change_seen['visibility']}")
    print("\nActions:" if result["actions"] else "\nNo action stands out.")
    for action in result["actions"]:
        print(f"  {action['priority']}. {action['text']}")


def cmd_impact(args):
    """The app's listing changes and, for each, the visibility score and ranks before against after."""
    app = config.app(args.app)
    database = history.connect()
    ids = [app.id] if args.only_app else [app.id] + app.competitors
    all_changes = app_changes(database, app, ids)
    all_changes.sort(key=lambda c: (c["day"], c["scope"], c["country"]))
    for number, change in enumerate(all_changes, 1):
        change["number"] = number
    if args.change:
        all_changes = [c for c in all_changes if c["number"] == args.change]
        if not all_changes:
            raise RuntimeError(f"No change {args.change}: run without --change to list them")
    rank_rows = history.ranks(database, app.id, days=None)
    terms = app.terms()
    popularity = history.popularity(database, terms)
    results = [impact.impact(c, rank_rows, popularity) if c["appId"] == app.id else c for c in all_changes]
    current = impact.scores(rank_rows, popularity)
    data = {"changes": results, "latestScore": {c: next((s for s in reversed(current) if s["country"] == c), None)
                                                for c in app.countries},
            "note": "Visibility is asco-kit's estimate (see asco/impact.py), not Apple's. A competitor's change is "
                    "listed for context, without a before and after."}
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return
    for country, latest in data["latestScore"].items():
        print(f"{country} visibility: {latest['score'] if latest else '–'}" + (f" ({latest['day']})" if latest else ""))
    if not results:
        print("\nNo listing change recorded yet: the history starts with the first `asco track`.")
    for change in results:
        who = "" if change["appId"] == app.id else f" (competitor {change['appId']})"
        print(f"\n#{change['number']} {change['day']} {change['scope']} in {change['country']}{who}")
        for field, values in change["fields"].items():
            print(f"  {field}: {values['before']!r} → {values['after']!r}")
        if change["added"] or change["removed"]:
            print(f"  terms added: {', '.join(change['added']) or '–'}; removed: {', '.join(change['removed']) or '–'}")
        for window in change.get("windows", []):
            status = "" if window["enough"] else f" (not enough yet: {window['daysBefore']} days before, {window['daysAfter']} after)"
            print(f"  {window['days']} days: score {window['scoreBefore']} → {window['scoreAfter']}{status}")
            if window["entered"]:
                print("    entered the results: " + ", ".join(
                    f"{t['term']} ({t['after']})" for t in window["terms"] if t["term"] in window["entered"]))
            if window["left"]:
                print(f"    left the results: {', '.join(window['left'])}")
            moved = sorted((t for t in window["terms"] if t["moved"]), key=lambda t: -abs(t["moved"]))[:args.top]
            for term in moved:
                print(f"    {term['term']}: {term['before']} → {term['after']}")


def cmd_backfill(args):
    """Apple Ads keeps weekly popularity for about a year: one request per app reads it all into the
    history, so a new app's dashboard starts with a year of demand rather than a single week."""
    database, report = history.connect(), []
    for app in selected_apps(args):
        terms = app.terms()
        if not terms:
            report.append({"app": app.name, "rows": 0, "note": "no keywords"})
            continue
        start, end = ads.last_week()
        start -= datetime.timedelta(weeks=args.weeks)
        client = ads.Ads(config.ads_account_for(app, args.account))
        rows = client.popularity(app.countries, terms=terms, period=(start, end))
        for row in rows:
            history.save_popularity(database, row, "WEEKLY_SUN_SAT")
        database.commit()
        listed = {(r["searchTerm"], r["countryOrRegion"]) for r in rows}
        weeks = sorted({r["week"] for r in rows})
        report.append({
            "app": app.name, "rows": len(rows), "from": weeks[0] if weeks else None, "to": weeks[-1] if weeks else None,
            "neverListed": sorted(f"{t} ({c})" for c in app.countries for t in {k.lower() for k in app.keywords(c)}
                                  if (t, c) not in listed),
        })
    print(json.dumps(report, indent=2, ensure_ascii=False))


def cmd_history(args):
    app = config.app(args.app)
    database = history.connect()
    rows = history.ranks(database, app.id, args.term, args.country, args.days)
    terms = sorted({row["term"] for row in rows})
    data = {"ranks": rows, "popularity": history.popularity(database, terms, args.country)}
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return
    # One line per term and country, the days across: easier to read as a trend.
    series = {}
    for row in rows:
        series.setdefault((row["term"], row["country"]), []).append(f"{row['day'][5:]}:{row['rank'] or '–'}")
    for (term, country), points in series.items():
        print(f"{country} {term}: {'  '.join(points)}")
    if data["popularity"]:
        print()
        table(data["popularity"], ["term", "country", "genre", "period", "popularity", "tier", "rank_in_genre"])


def listing_client(app, allow=()):
    """A client for the app on App Store Connect: the Developer key, which reads; with `allow`, the App Manager key,
    which sends only those writes and asks for Touch ID (when the client signs in, here)."""
    if not allow:
        return asc.Connect(config.require(app, "developer"))
    settings = config.require(app, "app_manager")
    print("Signing with the key that writes: confirm with Touch ID.")
    return asc.Connect(settings, allow=allow)


def read_proposal(path):
    with open(os.path.expanduser(path)) as file:
        return json.load(file)


def write_or_print(text, out=None):
    """A proposal to the file `out`, or to stdout."""
    if out:
        with open(os.path.expanduser(out), "w") as file:
            file.write(text + "\n")
        print(f"Written to {out}")
    else:
        print(text)
    return 0


def report_check(problems, warnings):
    """A check's warnings and problems; exit 1 on problems."""
    for warning in warnings:
        print(f"warning: {warning}")
    for problem in problems:
        print(f"problem: {problem}")
    print("passes" if not problems else f"{len(problems)} problems")
    return 1 if problems else 0


def cmd_listing_edit(args):
    """asco listing read|check|apply: the version being prepared (asco/listing.py)."""
    action, rest = args.words[0], args.words[1:]
    if len(rest) != (1 if action == "read" else 2):
        raise RuntimeError("usage: asco listing read <app> [--out FILE] | check <app> <proposal> [--offline] | "
                           "apply <app> <proposal> [--apply]")
    app = config.app(rest[0])
    if action == "read":
        return write_or_print(json.dumps(listing.read(listing_client(app), app.id), indent=2, ensure_ascii=False),
                              args.out)
    proposal = read_proposal(rest[1])
    if action == "check":
        current = None if args.offline else listing.read(listing_client(app), app.id)
        return report_check(*listing.check(proposal, current))
    # A dry run reads with the read key; only --apply signs with the key that writes, which asks first.
    listing.apply(listing_client(app, allow=asc.LISTING if args.apply else ()), app.id, proposal, args.apply)
    return 0


def cmd_listing(args):
    if args.words[0] in ("read", "check", "apply"):
        return cmd_listing_edit(args)
    if len(args.words) != 1:
        raise RuntimeError("usage: asco listing <app> [--live|--prepared] | read|check|apply …")
    app = config.app(args.words[0])
    shown = listing_client(app).listing(app.id, args.which)
    rows = [{"locale": locale, **{f: v for f, v in fields.items() if f in ("name", "subtitle", "keywords")}}
            for locale, fields in shown["locales"].items()]
    output(args, shown, rows, ["locale", "name", "subtitle", "keywords"])


def cmd_packs(args):
    """Apple-hosted asset packs (asco/packs.py): list reads with the read key; upload is a dry run, and writes with the
    App Manager key (Touch ID) only with --apply."""
    app = config.app(args.app)
    reader = listing_client(app)
    columns = ["version", "state", "internal", "external", "appStore", "created"]
    if args.action == "list":
        found = packs.packs(reader, app.id, args.pack)
        shown = [{**pack, "versions": packs.versions(reader, pack["id"])} for pack in found]
        if args.json:
            return output(args, shown)
        if not shown:
            print(f"{app.name} has no asset packs on App Store Connect yet (asco packs upload makes the first)")
        for pack in shown:
            print(f"{pack['pack']}" + (" (archived)" if pack["archived"] else "")
                  + (f", {pack['bytes']:,} bytes" if pack["bytes"] else ""))
            table(pack["versions"][:args.last], columns)
            print()
        return
    if len(args.words) != 1:
        raise RuntimeError("usage: asco packs upload <app> <archive.aar> [--apply] [--wait SECONDS]")
    path = os.path.expanduser(args.words[0])
    manifest = packs.manifest_of(path)
    problems = packs.check(manifest)
    existing = packs.packs(reader, app.id, manifest.get("assetPackID"))
    latest = packs.versions(reader, existing[0]["id"])[:1] if existing else []
    print(f"Upload {os.path.basename(path)} ({os.path.getsize(path):,} bytes) as asset pack "
          f"{manifest.get('assetPackID')!r} of {app.name}" + ("" if args.apply else ", dry run: nothing changes without --apply"))
    policy = next(iter(manifest.get("downloadPolicy") or {}), "?")
    print(f"  {policy}, {', '.join(manifest.get('platforms') or ())}; "
          + (f"a new version after {latest[0]['version']} ({latest[0]['state']})" if latest
             else "a new pack on App Store Connect" if not existing else "its first version"))
    for problem in problems:
        print(f"  problem: {problem}")
    if problems:
        raise RuntimeError("App Store Connect would refuse this archive: fix the manifest and package it again")
    if not args.apply:
        return
    writer = listing_client(app, allow=asc.PACKS)
    pack, row = packs.upload(writer, app.id, path, manifest, wait=args.wait)
    print(f"  {pack['pack']} version {row['version']}: {row['state']}" + (f" ({row['details']})" if row["details"] else ""))
    if row["state"] == "COMPLETE":
        print("Processed: internal TestFlight testers get it with any build of the app. External testers and the App "
              "Store get it once it passes review, submitted in App Store Connect (TestFlight → Asset Packs).")
    elif row["state"] == "FAILED":
        return 1
    else:
        print("Still processing: `asco packs list` shows when it's done (App Store Connect also sends an email).")


def cmd_assets(args):
    """The App Asset Library (asco/assets.py): list, groups and placements read with the read key; upload, place and
    order are dry runs, and write with the App Manager key (Touch ID) only with --apply."""
    app = config.app(args.app)
    reader = listing_client(app)
    dry = "" if args.apply else ", dry run: nothing changes without --apply"
    if args.action == "groups":
        found = assets.reference(reader, "placementProfileGroups").get("placementProfileGroups") or []
        return output(args, found, [{"group": g.get("placementProfileGroupId"), "platform": g.get("platform"),
                                     "display": g.get("displayClassId")} for g in found], ["group", "platform", "display"])
    if args.action == "upload":
        if not args.words:
            raise RuntimeError("usage: asco assets upload <app> <file>… [--category screenshots|creative] [--name …] [--apply]")
        category = assets.CATEGORIES[args.category]
        plan = assets.check_upload(reader, args.words, category)
        print(f"Upload to {app.name}'s asset library as {category}{dry}")
        for entry in plan:
            shown = "x".join(map(str, entry["dimensions"])) + ", " if entry["dimensions"] else ""
            print(f"  {entry['path']}: {entry['kind']}, {shown}{entry['size']:,} bytes"
                  + (f"\n    matches {'; '.join(entry['specs'])}" if entry["specs"] else ""))
            if entry["problem"]:
                print(f"    problem: {entry['problem']}")
        if any(entry["problem"] for entry in plan):
            raise RuntimeError("a file matches no specification: resize it to one of `asco assets groups`' devices first")
        if not args.apply:
            return
        writer = listing_client(app, allow=asc.ASSETS)
        library_id = assets.library(reader, app.id)
        for path in args.words:
            name = args.name if len(args.words) == 1 else None
            found = assets.upload(writer, library_id, path, category, name, wait=args.wait)
            print(f"  {path}: {found['id']} {found['state']}" + (f" {found['size']}" if found["size"] else "")
                  + (f" ({found['details']})" if found["details"] else ""))
        print("Uploaded. Place them with `asco assets place`.")
        return
    library_assets = assets.assets(reader, assets.library(reader, app.id))
    if args.action == "list":
        return output(args, library_assets, library_assets, ["id", "kind", "name", "file", "category", "state", "size",
                                                             "created"])
    if args.page and args.event:
        raise RuntimeError("--page or --event, not both")
    where = assets.event_surface(reader, app.id, args.event, live=args.action == "placements") if args.event else \
        assets.surface(reader, app.id, args.page, live=args.action == "placements")
    if args.action == "placements":
        found = assets.placements(reader, where, split_list(args.locale))
        if not args.json:
            print(where["label"])
        return output(args, {"surface": where["label"], "placements": found}, found,
                      ["locale", "type", "group", "position", "name", "state", "id"])
    if not args.words:
        raise RuntimeError(f"usage: asco assets {args.action} <app> <ids>… — see asco assets --help")
    writer = listing_client(app, allow=asc.ASSETS) if args.apply else None
    if args.action == "place":
        lines = assets.place(reader, writer, where, library_assets, args.words, args.type, args.group,
                             split_list(args.locale), args.replace)
    else:  # order
        locales = split_list(args.locale)
        if len(locales) != 1:
            raise RuntimeError("order needs one --locale: a group's order is per localization")
        lines = assets.order(reader, writer, where, locales[0], args.words)
    print(f"{args.action.capitalize()}{dry}")
    for line in lines:
        print(f"  {line}")
    if args.apply:
        print(f"Done. It goes to App Review with {where['label']}, {where['review']}.")


def event_rows(found):
    rows = []
    for event in found:
        start, end = events.span(event)
        rows.append({**event, "starts": (start or "")[:16].replace("T", " "), "ends": (end or "")[:16].replace("T", " "),
                     "locales": ",".join(event["locales"]) or "-", "badge": event["badge"] or "-"})
    return rows


def print_event(event, shown, problems):
    print(f"{event['referenceName']} ({event['id']}): {event['state']}\n"
          f"  {event['badge'] or 'no badge'}, {event['purpose'] or 'no purpose'}, priority {event['priority'] or '-'}, "
          f"primary locale {event['primaryLocale'] or '-'}\n"
          f"  deep link {event['deepLink'] or '-'}" + (f", {event['purchaseRequirement']}" if event["purchaseRequirement"] else ""))
    for schedule in event["territorySchedules"]:
        print(f"  {', '.join(schedule.get('territories') or [])}: shown from {schedule.get('publishStart')}, "
              f"{schedule.get('eventStart')} → {schedule.get('eventEnd')}")
    if not event["territorySchedules"]:
        print("  no schedule yet")
    for locale, text in event["locales"].items():
        slots = shown.get(locale) or {}
        print(f"\n{locale}:")
        for field in events.TEXT_FIELDS:
            value = text.get(field)
            print(f"  {field}: " + (f"{value}  [{len(value)}/{events.LIMITS[field]}]" if value else "(empty)"))
        for slot in ("card", "details"):
            item = slots.get(slot)
            print(f"  {slot}: " + (f"{item['kind']} {item['name'] or '-'} ({item['source']}, {item['state'] or '-'})"
                                   if item else "(none)"))
    if problems:
        print("\nBefore App Review:\n  " + "\n  ".join(problems))


def cmd_events(args):
    """In-app events (asco/events.py): list, show, read and check read with the read key; apply and submit
    are dry runs, and write with the App Manager key (Touch ID) only with --apply."""
    app = config.app(args.app)
    usage = {"show": "show <app> <event>", "read": "read <app> <event> [--out FILE]",
             "check": "check <app> <proposal.json> [--offline]", "apply": "apply <app> <proposal.json> [--apply]",
             "submit": "submit <app> <event> [--apply]"}
    if args.action != "list" and len(args.words) != 1:
        raise RuntimeError(f"usage: asco events {usage[args.action]}")
    proposal = read_proposal(args.words[0]) if args.action in ("check", "apply") else None
    if args.action == "check" and args.offline:
        return report_check(*events.check(proposal))
    reader = listing_client(app)
    if proposal is not None and not isinstance(proposal, dict):
        raise RuntimeError(f"{args.words[0]}: a proposal is a JSON object (asco/events.py)")
    found = events.events(reader, app.id)
    if args.action == "list":
        return output(args, found, event_rows(found), ["referenceName", "state", "badge", "priority", "starts", "ends",
                                                       "locales", "id"])
    current = events.find(found, proposal["id"] if proposal else args.words[0]) \
        if proposal is None or proposal.get("id") else None
    if args.action == "show":
        shown = events.media(reader, current)
        problems = events.ready(current, shown)
        if args.json:
            return output(args, {**current, "media": shown, "before_review": problems})
        return print_event(current, shown, problems)
    if args.action == "read":
        return write_or_print(json.dumps(events.read(current), indent=2, ensure_ascii=False), args.out)
    if args.action == "check":
        return report_check(*events.check(proposal, current))
    if args.action == "apply":
        found, event_id = events.apply(listing_client(app, allow=asc.APP_EVENTS) if args.apply else None, app.id,
                                       proposal, current, found)
        if event_id:
            print(f"Written: {event_id}. Next: its card and details page (`asco assets place {args.app} … --event "
                  f"{event_id}`), a look at App Store Connect's preview, then `asco events submit`.")
        return 0
    # submit
    plan = events.submit_plan(reader, app.id, current, found)
    print(f"Submit in-app event {current['referenceName']!r} ({current['state']}) of {app.name} to App Review"
          + ("" if args.apply else ", dry run: nothing changes without --apply"))
    print("  in the submission App Store Connect is preparing" if plan["submission"] else "  in a new review submission")
    for warning in plan["warnings"]:
        print(f"warning: {warning}")
    for problem in plan["problems"]:
        print(f"  problem: {problem}")
    if plan["problems"]:
        raise RuntimeError("not ready for App Review")
    if args.apply:
        submission = events.submit(listing_client(app, allow=asc.EVENT_REVIEW), app.id, current, plan)
        print(f"Submitted ({submission}). App Review usually answers within a day; `asco events list` shows its state.")
    return 0


# Apple Ads (asco/campaigns.py): keyword ideas and what they cost, campaigns and their reports; asco/manage.py changes them.

def latest_ranks(database, app_id, days=7):
    """{(term, country): rank or None} of the app's last recorded place for each term, within `days`."""
    latest = {}
    for row in history.ranks(database, app_id, days=days):  # ordered by day: the last one wins
        latest[(row["term"], row["country"])] = row["rank"]
    return latest


def latest_popularity(database, terms, country=None):
    """{(term, country): Apple Ads' 1–100} of the latest recorded period."""
    found = {}
    for row in history.popularity(database, terms, country):  # ordered by period
        if row["granularity"] == "WEEKLY_SUN_SAT":
            found[(row["term"], row["country"])] = row["popularity"]
    return found


def listing_words_by_country(database, app, countries):
    """{country: the words of the name, subtitle and keywords that country's search reads}."""
    return {c: set(suggest.words(" ".join(s.get(f) or "" for s in listing_now(database, app.id, c)
                                          for f in ("name", "subtitle", "keywords")))) for c in countries}


def money(value, currency=None):
    return "–" if value is None else f"{value:,.2f}" + (f" {currency}" if currency else "")


def app_campaigns(args, app, client):
    """The app's campaigns, or the one --campaign names (its ID, or part of its name)."""
    found = campaigns.campaigns(client, app.id)
    if args.campaign:
        wanted = args.campaign.lower()
        found = [c for c in found if str(c["id"]) == wanted or wanted in (c["name"] or "").lower()]
        if not found:
            raise RuntimeError(f"No campaign of {app.name} is {args.campaign!r}: asco ads campaigns {app.name} lists them")
    return found


def ads_keywords(args, app, client):
    """Apple's keyword ideas for the app, with each country's popularity, the app's organic place, whether the listing
    already holds them, and what they cost: the bid Apple suggests for those already in a campaign, and the target CPA
    of a new campaign per country."""
    countries = countries_for(args, app)
    seeds = args.terms or sorted({t.lower() for c in countries for t in app.keywords(c)})
    if not seeds:
        print("No seed terms: Apple's ideas without them are generic, not about this app "
              f"(name some, or asco keywords add {app.name} …)", file=sys.stderr)
    ideas = campaigns.keyword_ideas(client, app.id, seeds, countries)[:args.top]
    terms = [i["term"] for i in ideas]
    popularity = {}
    for start in range(0, len(terms), 50):
        for row in client.popularity(countries, terms=terms[start:start + 50]):
            popularity[(row["searchTerm"], row["countryOrRegion"])] = row.get("searchPopularity1to100")
    database = history.connect()
    organic = latest_ranks(database, app.id)
    words = listing_words_by_country(database, app, countries)
    bids = {}
    if not args.no_bids:
        start, end = campaigns.period(30)
        for campaign in campaigns.campaigns(client, app.id):
            for row in campaigns.keyword_rows(campaigns.report(client, "keywords", start, end, campaign["id"])):
                bids.setdefault((row["keyword"] or "").lower(), row)
    rows = []
    for idea in ideas:
        for country in countries:
            held = bids.get(idea["term"]) or {}
            rows.append({"term": idea["term"], "country": country, "popularity": popularity.get((idea["term"], country)),
                         "suggested": idea["suggested"], "organic": organic.get((idea["term"], country)),
                         "inListing": suggest.covered(idea["term"], words[country]),
                         "tracked": idea["term"] in {t.lower() for t in app.keywords(country)},
                         "bid": held.get("bid"), "suggestedBid": held.get("suggestedBid"), "cpt": held.get("cpt")})
    rows.sort(key=lambda r: (r["country"], -(r["popularity"] or 0), -(r["suggested"] or 0), r["term"]))
    prices = [campaigns.target_cpa(client, app.id, c) for c in countries]
    data = {"seeds": seeds, "keywords": rows, "targetCPA": prices,
            "note": "popularity is Apple Ads' 1–100 for the country (empty: not among the genre's listed terms); "
                    "suggested is relative within this answer only. suggestedBid exists only for keywords in a "
                    "campaign; targetCPA is what Apple suggests paying per install in a new campaign."}
    if args.json:
        return print(json.dumps(data, indent=2, ensure_ascii=False))
    table([{**r, "popularity": r["popularity"] or "–", "organic": r["organic"] or "–",
            "inListing": "yes" if r["inListing"] else "", "tracked": "yes" if r["tracked"] else "",
            "bid": money(r["bid"]) if r["bid"] is not None else "", "suggestedBid": money(r["suggestedBid"])
            if r["suggestedBid"] is not None else "", "cpt": money(r["cpt"]) if r["cpt"] is not None else ""}
           for r in rows],
          ["country", "term", "popularity", "suggested", "organic", "inListing", "tracked", "bid", "suggestedBid", "cpt"])
    print("\nTarget CPA Apple suggests for a new campaign: " + ", ".join(
        f"{p['country']} {money(p['amount'], p['currency'])}" + (f" ({p['category']})" if p["category"] else "")
        for p in prices))


def ads_cpa(args, app, client):
    """Apple's suggested target CPA per country, for a new Maximize Conversions campaign."""
    rows = [campaigns.target_cpa(client, app.id, c) for c in countries_for(args, app)]
    output(args, rows, [{**r, "amount": money(r["amount"])} for r in rows], ["country", "amount", "currency", "category"])


def ads_campaigns(args, app, client):
    """The app's campaigns (budget, bid strategy, countries, serving state) and their numbers over --days."""
    found = app_campaigns(args, app, client)
    start, end = campaigns.period(args.days)
    numbers = {r["id"]: r for r in campaigns.campaign_rows(campaigns.report(client, "campaigns", start, end), app.id)}
    rows = [{**c, **{k: v for k, v in numbers.get(c["id"], {}).items() if k not in ("id", "name", "serving")}}
            for c in found]
    data = {"period": {"from": start.isoformat(), "to": end.isoformat()}, "campaigns": rows,
            "total": campaigns.total(rows)}
    if args.json:
        return print(json.dumps(data, indent=2, ensure_ascii=False))
    print(f"{app.name}, Apple Ads campaigns, {start} → {end}")
    table([{**r, "countries": ",".join(r["countries"] or []), "budget": money(r["budget"], r["currency"]),
            "spend": money(r.get("spend")), "ttr": pct(r.get("ttr")), "cpt": money(r.get("cpt")),
            "cpi": money(r.get("cpi"))} for r in rows],
          ["id", "name", "serving", "strategy", "budget", "countries", "spend", "impressions", "taps", "installs",
           "ttr", "cpt", "cpi"])
    for r in rows:
        if r["reasons"]:
            print(f"  {r['name']}: {', '.join(r['reasons'])}")
    t = data["total"]
    print(f"\ntotal: {money(t['spend'], t['currency'])}, {t['impressions']:,} impressions, {t['taps']:,} taps, "
          f"{t['installs']:,} installs, CPT {money(t['cpt'])}, CPI {money(t['cpi'])}")


AD_COLUMNS = {
    "adgroups": ["campaign", "adGroup", "serving", "country", "spend", "impressions", "taps", "installs", "ttr", "cpt",
                 "cpi", "installRate"],
    "keywords": ["campaign", "keyword", "match", "country", "bid", "suggestedBid", "spend", "impressions", "taps",
                 "installs", "ttr", "cpt", "cpi", "installRate"],
    "terms": ["campaign", "term", "keyword", "source", "country", "spend", "impressions", "taps", "installs", "ttr",
              "cpt", "cpi", "installRate"]}


def ads_report(args, app, client):
    """One or every campaign's numbers over --days, per ad group, keyword or search term (--by)."""
    start, end = campaigns.period(args.days)
    rows = []
    for campaign in app_campaigns(args, app, client):
        found = campaigns.report(client, args.by, start, end, campaign["id"], by_country=args.by_country)
        rows += [{"campaign": campaign["name"], **r} for r in campaigns.SHAPES[args.by](found)]
    rows.sort(key=lambda r: (-(r.get("spend") or 0), -(r.get("impressions") or 0)))
    data = {"period": {"from": start.isoformat(), "to": end.isoformat()}, "by": args.by, "rows": rows,
            "total": campaigns.total(rows)}
    if args.json:
        return print(json.dumps(data, indent=2, ensure_ascii=False))
    print(f"{app.name}, Apple Ads by {args.by}, {start} → {end}")
    shown = rows[:args.limit]
    table([{**r, **{k: money(r.get(k)) for k in ("spend", "cpt", "cpi", "bid", "suggestedBid") if k in r},
            "ttr": pct(r.get("ttr")), "installRate": pct(r.get("installRate"))} for r in shown], AD_COLUMNS[args.by])
    if len(rows) > len(shown):
        print(f"… and {len(rows) - len(shown)} more (--limit, or --json for all)")
    t = data["total"]
    print(f"\ntotal: {money(t['spend'], t['currency'])}, {t['impressions']:,} impressions, {t['taps']:,} taps, "
          f"{t['installs']:,} installs, CPT {money(t['cpt'])}, CPI {money(t['cpi'])}")
    if args.by == "terms" and any(r["term"] == campaigns.SUPPRESSED for r in rows):
        hidden = campaigns.total([r for r in rows if r["term"] == campaigns.SUPPRESSED])
        print(f"terms Apple hides (fewer than 10 impressions each): {money(hidden['spend'])} of the spend, "
              f"{hidden['installs']} installs")


def ads_share(args, app, client):
    """The share of paid impressions the app's ads get per search term, per week."""
    rows = campaigns.impression_share(client, app.id, countries_for(args, app), weeks=args.weeks, terms=args.terms)
    if args.json:
        return print(json.dumps(rows, indent=2, ensure_ascii=False))
    last = max((r["week"] for r in rows), default=None)
    shown = [r for r in rows if args.all_weeks or r["week"] == last]
    print(f"{app.name}, share of paid impressions" + ("" if args.all_weeks else f", week of {last or '–'}")
          + " (a bucket, not an organic rank)")
    table([{**r, "share": f"{pct(r['low'])}–{pct(r['high'])}"} for r in shown][:args.limit],
          ["week", "country", "term", "share", "rank", "popularity"])


def ads_overlap(args, app, client):
    """Paid and organic per search term: terms that bring installs through ads against the app's organic place and
    the listing's words, with what that suggests."""
    start, end = campaigns.period(args.days)
    found = []
    for campaign in app_campaigns(args, app, client):
        found += campaigns.term_rows(campaigns.report(client, "terms", start, end, campaign["id"], by_country=True))
    terms = campaigns.merge_terms(found)
    countries = sorted({t["country"] for t in terms if t["country"]} | set(app.countries))
    database = history.connect()
    organic = latest_ranks(database, app.id)
    if args.rank:  # the places history doesn't have, one search each
        store = appstore.Store()
        for row in sorted(terms, key=lambda r: -(r.get("installs") or 0))[:args.limit]:
            key = (row["term"], row["country"])
            if row["country"] and key not in organic:
                organic[key] = store.rank(app.id, row["term"], row["country"])["rank"]
    words = listing_words_by_country(database, app, countries)
    tracked = {c: app.keywords(c) for c in countries}
    rows = campaigns.overlap(terms, organic, words, tracked)
    data = {"period": {"from": start.isoformat(), "to": end.isoformat()}, "terms": rows,
            "hidden": campaigns.total([r for r in found if r["term"] == campaigns.SUPPRESSED])}
    if args.json:
        return print(json.dumps(data, indent=2, ensure_ascii=False))
    print(f"{app.name}, paid and organic search, {start} → {end}")
    table([{**r, "spend": money(r["spend"]), "cpi": money(r["cpi"]), "organic": r["organic"] or "–",
            "inListing": "yes" if r["covered"] else "", "tracked": "yes" if r["tracked"] else "",
            "verdict": r["verdict"] or ""} for r in rows[:args.limit]],
          ["country", "term", "installs", "taps", "spend", "cpi", "organic", "inListing", "tracked", "verdict"])
    if not args.rank and any(r["organic"] is None and not r["tracked"] for r in rows):
        print("\norganic –: not in the history (untracked terms); --rank reads their places now, one search each")


# What each change reads besides --campaign: anything else given is refused, so a misplaced word never widens it.
ADS_CHANGE_INPUTS = {"pause": ("adgroup", "keyword", "match"), "enable": ("adgroup", "keyword", "match"),
                     "bid": ("adgroup", "keyword", "match", "amount", "force"), "budget": ("amount", "force"),
                     "add": ("terms", "adgroup", "match", "amount", "force"), "negative": ("terms", "adgroup", "match")}


def ads_change(args, app, client):
    """pause, enable, bid, budget, add, negative: the plan of one campaign's changes, and with --apply the changes."""
    action = args.action
    given = [name for name in ("terms", "adgroup", "keyword", "match", "amount", "force") if getattr(args, name)]
    unused = [name for name in given if name not in ADS_CHANGE_INPUTS[action]]
    if unused:
        raise RuntimeError(f"{action} doesn't take {', '.join('--' + n if n != 'terms' else 'terms' for n in unused)}"
                           + (": name a keyword with --keyword" if "terms" in unused else ""))
    if not args.campaign:
        raise RuntimeError(f"Say which campaign with --campaign (asco ads campaigns {app.name} lists them)")
    campaign = manage.pick(campaigns.campaigns(client, app.id), args.campaign, "campaign", app.name)
    if action in ("bid", "budget") and args.amount is None:
        raise RuntimeError(f"{action} needs --amount")
    if action in ("add", "negative") and not args.terms:
        raise RuntimeError(f"{action} needs the terms, each quoted")
    match = args.match.upper() if args.match else None
    if action in ("pause", "enable"):
        plan = manage.status_plan(client, campaign, "PAUSED" if action == "pause" else "ENABLED", args.adgroup,
                                  args.keyword, match)
    elif action == "bid":
        plan = manage.bid_plan(client, campaign, args.amount, args.adgroup, args.keyword, match, args.force)
    elif action == "budget":
        plan = manage.budget_plan(campaign, args.amount, args.force)
    elif action == "add":
        plan = manage.add_plan(client, campaign, args.terms, args.adgroup, match or "EXACT", args.amount, args.force)
    else:
        plan = manage.negative_plan(client, campaign, args.terms, args.adgroup, match or "EXACT")
    shown = [{"what": row["what"], "before": row["before"], "after": row["after"]} for row in plan]
    if not args.apply or not plan:
        if args.json:
            return print(json.dumps({"campaign": campaign["name"], "applied": False, "plan": plan}, indent=2, ensure_ascii=False))
        if not plan:
            return print(f"{campaign['name']}: nothing to change, it is already so.")
        table(shown, ["what", "before", "after"])
        return print("\nDry run: nothing was sent. Add --apply to send it (asks to confirm with Touch ID or the password).")
    # The person sees the changes before the prompt, whatever the output: on stderr when stdout is JSON.
    for row in shown:
        print(f"{row['what']}: {row['before']} → {row['after']}", file=sys.stderr if args.json else sys.stdout)
    results = manage.apply(manage.writer(client.account, plan), plan)
    if args.json:
        print(json.dumps({"campaign": campaign["name"], "applied": True, "results": results}, indent=2, ensure_ascii=False))
    else:
        for result in results:
            print(f"{result['state']}: {result['what']}" + (f" ({result['error']})" if result["error"] else ""))
        if len(results) < len(plan):
            print(f"{len(plan) - len(results)} later changes were not sent.")
    return 0 if all(result["done"] for result in results) and len(results) == len(plan) else 1


ADS_CHANGES = ("pause", "enable", "bid", "budget", "add", "negative")
ADS_ACTIONS = {**{action: ads_change for action in ADS_CHANGES}, "keywords": ads_keywords, "cpa": ads_cpa, "campaigns": ads_campaigns, "report": ads_report,
               "share": ads_share, "overlap": ads_overlap}


def cmd_ads(args):
    """Apple Ads for one app. Reading by default; pause, enable, bid, budget, add and negative show the change they
    would make and send it only with --apply, after Touch ID."""
    app = config.app(args.app)
    client = ads.Ads(config.ads_account_for(app, args.account))
    return ADS_ACTIONS[args.action](args, app, client)


def cmd_gap(args):
    """Where competitors rank for the app's terms and the app doesn't, from the history (no search)."""
    app = config.app(args.app)
    database = history.connect()
    mine = latest_ranks(database, app.id, args.days)
    theirs = {competitor: latest_ranks(database, competitor, args.days) for competitor in app.competitors}
    names = competitor_names(app.competitors)
    rows = []
    for country in countries_for(args, app):
        popular = latest_popularity(database, [t.lower() for t in app.keywords(country)], country)
        for term in sorted({t.lower() for t in app.keywords(country)}):
            places = sorted((ranks[(term, country)], competitor) for competitor, ranks in theirs.items()
                            if ranks.get((term, country)))
            rank = mine.get((term, country))
            ahead = [(place, c) for place, c in places if rank is None or place < rank]
            best = places[0] if places else None
            rows.append({"country": country, "term": term, "popularity": popular.get((term, country)), "rank": rank,
                         "best": best[0] if best else None,
                         "competitor": names.get(best[1], best[1]) if best else None,
                         "ahead": len(ahead), "inTop10": sum(1 for place, _ in places if place <= 10),
                         "gap": bool(best and best[0] <= 10 and (rank is None or rank > 10))})
    rows.sort(key=lambda r: (not r["gap"], -(r["popularity"] or 0), r["country"], r["term"]))
    if args.json:
        return print(json.dumps(rows, indent=2, ensure_ascii=False))
    if not app.competitors:
        print(f"{app.name} follows no competitors: asco competitors add {app.name} <IDs…>, then asco track")
    table([{**r, "popularity": r["popularity"] or "–", "rank": r["rank"] or "–", "best": r["best"] or "–",
            "competitor": r["competitor"] or "", "gap": "gap" if r["gap"] else ""} for r in rows],
          ["country", "term", "popularity", "rank", "best", "competitor", "ahead", "inTop10", "gap"])
    print("\ngap: a competitor is in the first 10 results and the app isn't. Ranks are the history's latest, "
          f"within {args.days} days (asco track reads them).")


def cmd_check(args):
    result = check.check(name=args.name, subtitle=args.subtitle, keywords=args.keywords)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("lengths: " + ", ".join(f"{k} {v}/{check.LIMITS[k]}" for k, v in result["length"].items()))
        for problem in result["problems"]:
            print(f"problem: {problem}")
        for warning in result["warnings"]:
            print(f"warning: {warning}")
    return 1 if result["problems"] else 0


def cmd_doctor(args):
    """What's set up and what works, without printing any secret."""
    report = {"home": config.home(), "accounts": {}, "apps": {}}
    accounts = config.read_toml("accounts.toml")
    for name, services in accounts.items():
        for service in ("developer", "app_manager", "sales_and_reports", "ads"):
            if service not in services:
                continue
            try:
                account = config.account(name, service)
                warning = keys.check(account)
                if service == "ads":
                    ads.Ads(account).access_token()  # a real sign-in: Apple accepts the key
                elif service == "developer":
                    asc.Connect(account).get("v1/apps", {"limit": 1})
                elif service == "sales_and_reports":
                    # A real request for a past day: a report, or none for a day without sales, means the role reads them.
                    day = (datetime.date.today() - datetime.timedelta(days=3)).isoformat()
                    sales.report(asc.Connect(account), account["vendor_number"], "sales", day)
                # The App Manager key isn't signed here: that would ask for Touch ID.
                status = f"ok ({account.get('key') or 'file'})" + (f"; warning: {warning}" if warning else "")
            except RuntimeError as error:
                status = f"error: {error}"
            report["accounts"][f"{name}.{service}"] = status
    following = config.apps()
    for name, app in following.items():
        report["apps"][name] = {"id": app.id, "account": app.account, "countries": app.countries,
                                "keywords": {c: len(app.keywords(c)) for c in app.countries},
                                "dashboard": app.dashboard}
    # What to do next, in order, for a setup that isn't complete.
    steps = []
    if not any("ads" in services for services in accounts.values()):
        steps.append("Apple Ads (popularity): asco setup-ads-key <account>, then asco setup-ads <account> --client-id … "
                     "--team-id … --key-id … --account-id …")
    if not any("developer" in services for services in accounts.values()):
        steps.append("App Store Connect (your app's keywords and subtitle): a team key with the Developer role, then "
                     "asco setup-asc <account> --role developer --key-id … --issuer-id … --p8 <file> --delete-p8")
    if not following:
        steps.append("Follow an app: asco app add <name> <App Store ID> --country IT,US")
    for name, app in following.items():
        if not any(app.keywords(c) for c in app.countries):
            steps.append(f"Keywords for {name}: asco keywords add {name} <terms…>, then asco backfill {name}")
        if not app.competitors:
            steps.append(f"Competitors for {name} (optional): asco competitors add {name} <IDs…>")
    if following and not schedule.status().get("installed"):
        steps.append("Track every day: asco schedule install")
    if steps:
        report["next"] = steps
    print(json.dumps(report, indent=2, ensure_ascii=False))


def cmd_setup_ads_key(args):
    """Makes the account's Apple Ads key inside the Secure Enclave and prints its public key."""
    name = f"{args.account}-ads"
    public = keys.create_enclave_key(name)
    print(public)
    print(f"""
The private key is in this Mac's Secure Enclave and can't be read or copied (keychain name: se:{name}).

1. ads.apple.com → Account Settings → API: paste the public key above, Save.
2. With the clientId, teamId and keyId Apple then shows:
   asco setup-ads {args.account} --client-id SEARCHADS.… --team-id SEARCHADS.… --key-id … --account-id <ad account ID>
3. asco doctor""")


@editing("accounts.toml")
def cmd_setup_ads(args):
    values = {"client_id": args.client_id, "team_id": args.team_id, "key_id": args.key_id,
              "key": f"se:{args.account}-ads", "account_id": int(args.account_id)}
    keys.check(values)  # the enclave key exists
    write_section("accounts.toml", f"{args.account}.ads", values, args.force)
    print(f"[{args.account}.ads] written to {config.path('accounts.toml')}; check it with: asco doctor")


def write_section(name, header, values, force=False):
    """Puts `[header]` with `values` in a TOML file of ours, replacing the section with --force. Only
    flat sections of strings and integers, which is all accounts.toml has."""
    file = config.path(name)
    try:
        with open(file) as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        lines = []
    if f"[{header}]" in (line.strip() for line in lines):
        if not force:
            raise RuntimeError(f"{file} already has [{header}]: --force replaces it")
        start = [line.strip() for line in lines].index(f"[{header}]")
        end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
        lines[start:end] = []
    while lines and not lines[-1].strip():
        lines.pop()
    section = [f"[{header}]"] + [f"{key} = {value if isinstance(value, int) else json.dumps(str(value))}"
                                 for key, value in values.items()]
    os.makedirs(config.home(), mode=0o700, exist_ok=True)
    with open(file, "w") as handle:
        handle.write("\n".join(lines + ([""] if lines else []) + section) + "\n")


@editing("accounts.toml")
def cmd_setup_asc(args):
    """Adds an App Store Connect team key to an account: imports the .p8 into the keychain as
    non-extractable, writes the IDs, and with --delete-p8 removes the downloaded file. Prints no ID."""
    p8 = os.path.expanduser(args.p8)
    if not os.path.exists(p8):
        raise RuntimeError(f"{p8} doesn't exist")
    role = args.role
    if role == "sales-and-reports" and not (args.vendor_number or "").isdigit():
        raise RuntimeError("sales-and-reports needs --vendor-number (App Store Connect → Payments and Financial Reports, top left)")
    service = role.replace("-", "_")
    name = f"{args.account}-{role}"
    if service in config.read_toml("accounts.toml").get(args.account, {}) and not args.force:
        raise RuntimeError(f"{config.path('accounts.toml')} already has [{args.account}.{service}]: --force replaces it")
    keys.readable(p8)  # before anything is replaced: a bad file leaves the working key where it is
    if args.force:
        keys.remove(name)
    if role == "app-manager":
        # The key that writes asks for Touch ID on every use: whoever changes the listing is at the Mac.
        keys.import_touchid(name, p8)
        values = {"key_id": args.key_id, "issuer_id": args.issuer_id, "key": f"touchid:{name}"}
        where = f"sealed by this Mac's Secure Enclave in {config.path('keys', name + '.tid')}: every use asks for Touch ID"
    else:
        # The reading keys (Developer; Sales and Reports) sign without asking: the morning's track runs unattended.
        keys.import_p8(name, p8)
        values = {"key_id": args.key_id, "issuer_id": args.issuer_id, "key": f"keychain:{name}"}
        if role == "sales-and-reports":
            values["vendor_number"] = args.vendor_number
        where = f"in the login keychain as \"asco-kit: {name}\", non-extractable"
    write_section("accounts.toml", f"{args.account}.{service}", values, args.force)
    print(f"[{args.account}.{service}] written to {config.path('accounts.toml')}; the key is {where}.")
    if args.delete_p8:
        os.remove(p8)
        print(f"Deleted {p8}.")
    else:
        print(f"{p8} is still on disk: delete it (and any copy) once `asco doctor` says ok.")


def parser():
    root = argparse.ArgumentParser(prog="asco", description=__doc__.splitlines()[0])
    root.add_argument("--json", action="store_true", help="print JSON")
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, function, help):
        sub = commands.add_parser(name, help=help, description=help)
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
        sub.set_defaults(function=function)
        return sub

    sub = command("app", cmd_app, "An app's public data, or follow one: app add <name> <ID>, app list, app remove <name>")
    sub.add_argument("words", nargs="+", metavar="app | add <name> <ID> | list | remove <name>")
    sub.add_argument("--country", help="comma-separated, e.g. IT,US (default: the app's; for add, US)")
    sub.add_argument("--account", help="add: the accounts.toml entry (default: the only one)")
    sub.add_argument("--genre", choices=config.GENRES, help="add: Apple Ads genre when the category has no clear one")
    sub.add_argument("--dashboard", help="add: the app's Claude dashboard link")
    sub.add_argument("--testflight", help="add: the Claude page where the app's What to Test drafts are reviewed")
    sub.add_argument("--force", action="store_true", help="add: replace an app already there")
    sub.add_argument("--unreleased", action="store_true",
                     help="add: an app not on the App Store yet (App Store Connect's ID, under App Information)")

    sub = command("page", cmd_page,
                  "Any app's public product page per country: texts, icon and screenshots per device in their "
                  "order (iTunes Lookup; no subtitle, in-app purchases or previews)")
    sub.add_argument("apps", nargs="+", metavar="app", help="names from apps.toml or App Store IDs")
    sub.add_argument("--web", action="store_true",
                     help="also read each app's web page (one request per app and country): subtitle, in-app "
                          "purchases with prices, similar apps. Not an API: it can stop working")
    sub.add_argument("--country", help="comma-separated, e.g. IT,US (default: the app's when one followed app "
                                       "is named, else US)")

    sub = command("keywords", cmd_keywords,
                  "The terms followed for an app: add, remove or list them; suggest scores candidates for one country")
    sub.add_argument("action", choices=("add", "remove", "list", "suggest"))
    sub.add_argument("app")
    sub.add_argument("terms", nargs="*")
    sub.add_argument("--country", help="one country (default: every country of the app; suggest needs one)")
    sub.add_argument("--top", type=int, default=25, help="suggest: candidates to look up in search (default 25)")
    sub.add_argument("--seeds", type=int, default=25, help="suggest: the app's words to ask Apple Ads about (default 25)")
    sub.add_argument("--hints", action="store_true",
                     help="suggest: read the autocomplete's demand for candidates Apple doesn't list (slower)")

    sub = command("search", cmd_search, "The apps the App Store returns for a term")
    sub.add_argument("term")
    sub.add_argument("--country", help="comma-separated (default US)")
    sub.add_argument("--limit", type=int, default=25)

    sub = command("rank", cmd_rank, "Where an app ranks for terms (iTunes Search, first 200)")
    sub.add_argument("app")
    sub.add_argument("terms", nargs="*", help="default: the app's keywords in apps.toml")
    sub.add_argument("--country")

    sub = command("popularity", cmd_popularity, "Apple Ads search term popularity, weekly or monthly")
    sub.add_argument("terms", nargs="*")
    sub.add_argument("--app", help="takes countries, keywords, genre and account from apps.toml")
    sub.add_argument("--country")
    sub.add_argument("--genre", choices=config.GENRES)
    sub.add_argument("--monthly", action="store_true", help="the last published month instead of week")
    sub.add_argument("--top", type=int, help="the N most searched terms of the genre")
    sub.add_argument("--contains", help="terms containing this text")
    sub.add_argument("--account", help="accounts.toml entry with Apple Ads")

    sub = command("competitors", cmd_competitors,
                  "An app and its competitors side by side, or follow some: competitors add|remove <app> <IDs…>")
    sub.add_argument("words", nargs="+", metavar="app [IDs…] | add|remove <app> <IDs…>")
    sub.add_argument("--country")

    sub = command("track", cmd_track, "Read today's ranks and the last week's popularity into the history")
    sub.add_argument("app", nargs="?")
    sub.add_argument("--all", action="store_true", help="every app in apps.toml")
    sub.add_argument("--no-popularity", action="store_true")
    sub.add_argument("--account")

    sub = command("export", cmd_export, "An app's recorded ranks (its own and competitors') and popularity, as JSON")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=90)
    sub.add_argument("--out", help="write to this file instead of printing")
    sub.add_argument("--rows", metavar="FOLDER",
                     help="write ranks, popularity, visibility and changes as .json files of flat rows, for a dashboard")
    sub.add_argument("--offline", action="store_true", help="don't look up the apps' names")

    sub = command("schedule", cmd_schedule, "Run `track --all` every day with launchd (install, remove, status)")
    sub.add_argument("action", choices=("install", "remove", "status"))
    sub.add_argument("--at", default="09:30", help="HH:MM, local time (default 09:30)")

    sub = command("reviews", cmd_reviews,
                  "Ratings per country (the app and its competitors) and the latest reviews, read into the history")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=90, help="reviews from the last N days (default 90)")
    sub.add_argument("--country", help="reviews from one country only")
    sub.add_argument("--pages", type=int, default=3, help="competitors' feed pages of 50 to read per country (default 3)")
    sub.add_argument("--limit", type=int, default=20, help="reviews to print (default 20)")
    sub.add_argument("--offline", action="store_true", help="only what the history has")

    sub.add_argument("--unanswered", action="store_true", help="only the app's own reviews without an answer, with ids")

    sub = command("crashes", cmd_crashes,
                  "What breaks on people's devices: TestFlight feedback crashes, hangs and slow launches, App Store crashes "
                  "(Xcode's Organizer) and their counts per version, grouped by signature")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=14, help="TestFlight feedback and counts from the last N days (default 14)")
    sub.add_argument("--organizer", metavar="FOLDER", help=f"where Xcode keeps Organizer data (default {crashes.ORGANIZER})")

    sub = command("reply", cmd_reply, "Answer one of the app's reviews (dry run; --apply sends it with the App Manager key)")
    sub.add_argument("app")
    sub.add_argument("review", help="the review's id, as asco reviews --unanswered prints it (asc:…)")
    sub.add_argument("text", help="the answer, or - to read it from stdin")
    sub.add_argument("--apply", action="store_true", help="send it (Touch ID)")

    sub = command("testflight", cmd_testflight,
                  "TestFlight: builds <app>, show <app> [build], groups <app>; notes <app> <build> <text> and send <app> "
                  "<build> --group … are dry runs, --apply writes with the App Manager key")
    sub.add_argument("action", choices=("builds", "show", "groups", "notes", "send"))
    sub.add_argument("app")
    sub.add_argument("build", nargs="?", default="latest", help="its build number, or latest (default)")
    sub.add_argument("text", nargs="?", help="notes: What to Test, or - to read it from stdin")
    sub.add_argument("--version", help="the version, when two share the build number")
    sub.add_argument("--limit", type=int, default=10, help="builds to read, newest first (default 10)")
    sub.add_argument("--locale", help="notes: locales, comma-separated, for the same text (default: the only one there is)")
    sub.add_argument("--group", help="send: group names, comma-separated, as testflight groups lists them")
    sub.add_argument("--apply", action="store_true", help="notes, send: write App Store Connect (Touch ID)")

    sub = command("demand", cmd_demand, "Search demand estimated from the App Store's autocomplete, for terms Apple Ads doesn't list")
    sub.add_argument("terms", nargs="+")
    sub.add_argument("--country", required=True, help="countries, comma-separated")

    sub = command("locales", cmd_locales, "Per country, the listing languages its App Store searches and which the app fills")
    sub.add_argument("app")
    sub.add_argument("--country", help="countries, comma-separated (default: the app's)")

    sub = command("sales", cmd_sales, "Pre-orders and downloads per day and country (Sales and Trends; the reports key)")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=30, help="days back to read (default 30; Apple keeps a year)")
    sub.add_argument("--offline", action="store_true", help="only what the history has")

    sub = command("analytics", cmd_analytics,
                  "Impressions, product page views and Get taps per day (Analytics reports; the Sales and Reports key)")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=30)
    sub.add_argument("--by", choices=("territory", "source", "device", "page", "referrer", "campaign"),
                     help="also split by this (referrer: the app or site people came from; campaign: an App Store "
                          "link's ct=)")
    sub.add_argument("--offline", action="store_true", help="only what the history has")

    sub = command("usage", cmd_usage,
                  "Who opens the app after downloading it: active devices, sessions, installs and deletions per day "
                  "(Analytics reports; the Sales and Reports key)")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=30)
    sub.add_argument("--by", choices=history.USAGE_GROUPS, help="also split by this (source: where the download came from)")
    sub.add_argument("--retention", action="store_true",
                     help="use by how long ago the app was downloaded, instead of per day")
    sub.add_argument("--offline", action="store_true", help="only what the history has")

    sub = command("reports", cmd_reports,
                  "Analytics reports: request <app> switches them on with a temporary Admin key; status <app> lists them")
    sub.add_argument("action", choices=("request", "status"))
    sub.add_argument("app")
    sub.add_argument("--key-id", help="request: the temporary Admin key's ID")
    sub.add_argument("--issuer-id", help="request: your Issuer ID")
    sub.add_argument("--p8", help="request: the temporary Admin key's .p8 (read once, never stored)")
    sub.add_argument("--delete-p8", action="store_true", help="request: delete the .p8 afterwards")

    sub = command("report", cmd_report,
                  "What changed over the last days against the days before (funnel, sources, countries, search, "
                  "ratings, the last listing change) and the actions it suggests")
    sub.add_argument("app")
    sub.add_argument("--days", type=int, default=7, help="the period, ending at the latest day with data (default 7)")

    sub = command("impact", cmd_impact, "Listing changes, and the visibility and ranks before and after each")
    sub.add_argument("app")
    sub.add_argument("--change", type=int, help="only this change (its number in the list)")
    sub.add_argument("--only-app", action="store_true", help="leave out competitors' changes")
    sub.add_argument("--top", type=int, default=5, help="terms that moved most, per window (default 5)")

    sub = command("backfill", cmd_backfill, "Read past weeks of Apple Ads popularity into the history (about a year is kept)")
    sub.add_argument("app", nargs="?")
    sub.add_argument("--all", action="store_true", help="every app in apps.toml")
    sub.add_argument("--weeks", type=int, default=52)
    sub.add_argument("--account")

    sub = command("history", cmd_history, "Ranks and popularity recorded by track")
    sub.add_argument("app")
    sub.add_argument("--term")
    sub.add_argument("--country")
    sub.add_argument("--days", type=int, default=30)

    sub = command("listing", cmd_listing,
                  "The listing per locale: <app> (live or prepared), read <app>, check <app> <proposal>, apply <app> <proposal>")
    sub.add_argument("words", nargs="+", metavar="app | read <app> | check <app> <proposal> | apply <app> <proposal>")
    sub.add_argument("--out", help="read: write the JSON here")
    sub.add_argument("--offline", action="store_true", help="check: don't read App Store Connect")
    sub.add_argument("--apply", action="store_true",
                     help="apply: write App Store Connect (with the key that writes, which asks first); without it a dry run")
    group = sub.add_mutually_exclusive_group()
    group.add_argument("--live", dest="which", action="store_const", const="live")
    group.add_argument("--prepared", dest="which", action="store_const", const="prepared")
    sub.set_defaults(which="newest")

    sub = command("assets", cmd_assets,
                  "The App Asset Library: list <app>, groups <app>, placements <app>; upload <app> <files>, place <app> "
                  "<asset ids>, order <app> <placement ids> are dry runs, --apply writes with the App Manager key")
    sub.add_argument("action", choices=("list", "groups", "placements", "upload", "place", "order"))
    sub.add_argument("app")
    sub.add_argument("words", nargs="*", metavar="file | id", help="upload: files; place: asset ids; order: placement ids")
    sub.add_argument("--category", choices=sorted(assets.CATEGORIES), default="screenshots",
                     help="upload: screenshots (screenshots and app previews, the default) or creative (header, "
                          "in-app event and search assets)")
    sub.add_argument("--name", help="upload: the asset's name in App Store Connect (one file)")
    sub.add_argument("--wait", type=int, default=180, help="upload: seconds to wait for processing (default 180)")
    sub.add_argument("--page", help="placements, place, order: a custom product page (its name) instead of the "
                                    "version being prepared")
    sub.add_argument("--event", help="placements, place: an in-app event (its reference name or id) instead of the "
                                     "version being prepared: --type EVENT_CARD_ASSET or EVENT_DETAILS_PAGE_ASSET")
    sub.add_argument("--locale", help="placements, place: locales, comma-separated (default: all); order: one")
    sub.add_argument("--type", help="place: the placement type, e.g. APP_SCREENSHOT, APP_PREVIEW, PRODUCT_PAGE_HEADER_ASSET")
    sub.add_argument("--group", help="place: the placement group, e.g. IPHONE_DYNAMIC_ISLAND_LARGE_PROFILE (asco assets groups)")
    sub.add_argument("--replace", metavar="PLACEMENT", help="place: put the one asset in this placement's position")
    sub.add_argument("--apply", action="store_true", help="upload, place, order: write App Store Connect (Touch ID)")

    sub = command("events", cmd_events,
                  "In-app events: list <app>, show <app> <event>, read <app> <event> (a proposal to edit), check <app> "
                  "<proposal>; apply "
                  "<app> <proposal> (creates or changes one) and submit <app> <event> (to App Review) are dry runs, "
                  "--apply writes with the App Manager key")
    sub.add_argument("action", choices=("list", "show", "read", "check", "apply", "submit"))
    sub.add_argument("app")
    sub.add_argument("words", nargs="*", metavar="event | proposal",
                     help="an event's reference name or id, or a proposal's JSON file (format in asco/events.py)")
    sub.add_argument("--out", help="read: write the proposal to this file")
    sub.add_argument("--offline", action="store_true", help="check: without App Store Connect")
    sub.add_argument("--apply", action="store_true", help="apply, submit: write App Store Connect (Touch ID)")

    sub = command("packs", cmd_packs,
                  "Apple-hosted asset packs: list <app> (versions and where they're released); upload <app> <archive.aar> "
                  "is a dry run, --apply uploads a new version with the App Manager key")
    sub.add_argument("action", choices=("list", "upload"))
    sub.add_argument("app")
    sub.add_argument("words", nargs="*", metavar="archive", help="upload: the .aar from `xcrun ba-package`")
    sub.add_argument("--pack", help="list: only this asset pack ID")
    sub.add_argument("--last", type=int, default=5, help="list: versions shown per pack (default 5)")
    sub.add_argument("--wait", type=int, default=600, help="upload: seconds to wait for processing (default 600)")
    sub.add_argument("--apply", action="store_true", help="upload: write App Store Connect (Touch ID)")

    sub = command("ads", cmd_ads,
                  "Apple Ads for an app: keywords (ideas, popularity, organic place, bids), cpa (target CPA per "
                  "country), campaigns, report (per ad group, keyword or search term), share (impression share), "
                  "overlap (paid against organic search). Changes to one --campaign, dry runs until --apply (which "
                  "asks to confirm): pause | enable (the campaign, or its --adgroup, or a --keyword), bid --amount (a --keyword, "
                  "or an --adgroup's default), budget --amount (daily), add <terms> (keywords), negative <terms>")
    sub.add_argument("action", choices=tuple(ADS_ACTIONS))
    sub.add_argument("app")
    sub.add_argument("terms", nargs="*", help="keywords: seed terms (default: the app's); share: only these terms; "
                                              "add, negative: the terms to add")
    sub.add_argument("--adgroup", help="changes: one ad group of the campaign, its ID or part of its name")
    sub.add_argument("--keyword", help="pause, enable, bid: this keyword's text")
    sub.add_argument("--match", choices=("exact", "broad", "phrase", "EXACT", "BROAD", "PHRASE"),
                     help="pause, enable, bid: only the keyword with this match (default: every match of it); add, "
                          "negative: the match of the new terms (default exact; phrase only for negative)")
    sub.add_argument("--amount", help="bid, budget: the new amount in the account's currency; add: the "
                                                  "new keywords' bid (default: the ad group's)")
    sub.add_argument("--force", action="store_true",
                     help=f"bid, budget, add: allow a bid above {manage.MAX_BID:.2f} or a daily budget above "
                          f"{manage.MAX_BUDGET:.2f}")
    sub.add_argument("--apply", action="store_true", help="changes: send them to Apple Ads, after a prompt to "
                                                          "confirm (Touch ID or the password); without it a dry run")
    sub.add_argument("--country", help="comma-separated (default: the app's countries)")
    sub.add_argument("--campaign", help="campaigns, report, overlap: one campaign, its ID or part of its name")
    sub.add_argument("--days", type=int, default=30, help="campaigns, report, overlap: the last N full days (default 30)")
    sub.add_argument("--by", choices=("adgroups", "keywords", "terms"), default="keywords",
                     help="report: per ad group, keyword (default, with Apple's suggested bid) or search term")
    sub.add_argument("--by-country", action="store_true", help="report: split each row by country")
    sub.add_argument("--top", type=int, default=40, help="keywords: ideas kept (default 40)")
    sub.add_argument("--no-bids", action="store_true", help="keywords: skip the campaigns' keyword reports")
    sub.add_argument("--weeks", type=int, default=1, help="share: published weeks to read, at most 4 (default 1)")
    sub.add_argument("--all-weeks", action="store_true", help="share: print every week read, not only the last")
    sub.add_argument("--rank", action="store_true",
                     help="overlap: read the organic place of terms the history lacks (one search each)")
    sub.add_argument("--limit", type=int, default=40, help="rows printed (default 40; --json has all)")
    sub.add_argument("--account", help="the accounts.toml entry with the Apple Ads key (default: the app's)")

    sub = command("gap", cmd_gap,
                  "The app's terms where a competitor is in the first 10 results and the app isn't, from the history")
    sub.add_argument("app")
    sub.add_argument("--country", help="comma-separated (default: the app's countries)")
    sub.add_argument("--days", type=int, default=7, help="ranks recorded within the last N days (default 7)")

    sub = command("check", cmd_check, "Check name, subtitle and keywords against the App Store's rules")
    sub.add_argument("--name")
    sub.add_argument("--subtitle")
    sub.add_argument("--keywords")

    command("doctor", cmd_doctor, "What's configured and whether the keys sign in")

    sub = command("setup-ads-key", cmd_setup_ads_key, "Make an account's Apple Ads key in the Secure Enclave")
    sub.add_argument("account")

    sub = command("setup-ads", cmd_setup_ads, "Write an account's Apple Ads IDs (after setup-ads-key)")
    sub.add_argument("account")
    sub.add_argument("--client-id", required=True)
    sub.add_argument("--team-id", required=True)
    sub.add_argument("--key-id", required=True)
    sub.add_argument("--account-id", required=True, type=int, help="the ad account's ID")
    sub.add_argument("--force", action="store_true", help="replace the account's existing [ads]")

    sub = command("setup-asc", cmd_setup_asc, "Import an App Store Connect team key (.p8) into the keychain")
    sub.add_argument("account")
    sub.add_argument("--key-id", required=True)
    sub.add_argument("--issuer-id", required=True)
    sub.add_argument("--p8", required=True, help="the downloaded AuthKey_….p8")
    sub.add_argument("--delete-p8", action="store_true", help="delete the .p8 once imported")
    sub.add_argument("--role", choices=("developer", "app-manager", "sales-and-reports"), default="developer",
                     help="the key's role on App Store Connect (default developer): developer reads, unattended; "
                          "app-manager writes the listing and asks for Touch ID on every use; sales-and-reports "
                          "reads sales and Analytics reports and needs --vendor-number")
    sub.add_argument("--vendor-number", help="sales-and-reports: App Store Connect → Payments and Financial Reports, top left")
    sub.add_argument("--force", action="store_true", help="replace the account's existing key")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.function(args) or 0
    # Ours, and a file that isn't there or doesn't parse (a proposal, apps.toml): one line, not a traceback.
    except (RuntimeError, OSError, ValueError) as error:
        print(f"asco: {error}", file=sys.stderr)
        return 2
    finally:
        history.close_all()
