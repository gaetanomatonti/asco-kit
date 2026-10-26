"""`asco report`: what changed for an app over a period, against the period before, and what to do about it.

build() is pure: it takes rows read from the history (see cli.cmd_report) and returns sections and actions,
so its rules can be tested on made-up histories. Every rule and threshold is here, with why:

- **Volume first.** Rates over a handful of events say nothing: a rate is judged only above min_impressions
  and min_page_views.
- **Search view rate** (product page views ÷ impressions, from App Store search): people saw the icon, name
  and subtitle in results and didn't open the page. Below low_search_view_rate the listing's first look
  isn't convincing (icon, name, subtitle, first screenshots shown in results).
- **Page conversion** (pre-orders and downloads ÷ product page views): people opened the page and didn't
  get the app. Below low_page_conversion, the screenshots and description are the suspects.
- **Drops**: a source or country losing more than `drop` of its impressions against the period before, when it
  had at least min_impressions before.
- **Search terms**: popular terms (Apple Ads popularity ≥ `popular`) where the app isn't in the results, and
  tracked terms Apple never lists and the app doesn't rank for (room to give to better words).
- **Order**: low reviews first (they can point at a bug), then the funnel (first look, page), then drops,
  missed searches and ratings, then keyword housekeeping.
- **Ratings**: an app with min_downloads downloads but fewer than few_ratings ratings in a country should ask for
  them; any new review at or below low_rating is listed to read (and answer); an older one (within
  unanswered_days) still without an answer is listed again.

The thresholds are asco-kit's rules of thumb for a young app, not Apple's numbers: an app's `[<app>.report]` table in
apps.toml overrides any of them.
"""
import datetime as dt

THRESHOLDS = {
    "min_impressions": 100, "min_page_views": 30, "low_search_view_rate": 0.05, "low_page_conversion": 0.20,
    "drop": 0.30, "popular": 40, "min_downloads": 20, "few_ratings": 10, "low_rating": 2,
    "unanswered_days": 90,  # how far back a low review without an answer is still worth one
}


def window(days, last_day):
    """(start, end) of the period ending on last_day, and of the period before it, as ISO dates."""
    end = dt.date.fromisoformat(last_day)
    start = end - dt.timedelta(days=days - 1)
    return (start.isoformat(), end.isoformat()), ((start - dt.timedelta(days=days)).isoformat(),
                                                   (start - dt.timedelta(days=1)).isoformat())


def within(rows, span):
    return [r for r in rows if span[0] <= r["day"] <= span[1]]


def rate(part, whole):
    return round(part / whole, 3) if whole else None


def change(now, before, at_least=10):
    """The relative change, or None when the period before had too little to compare with."""
    return round((now - before) / before, 3) if before and before >= at_least else None


def release_day(sales):
    """The first day with downloads: the app's release, when every pre-order becomes a download."""
    return min((r["day"] for r in sales if r["kind"] == "download" and r["units"]), default=None)


def acquired(sales, span, key=None):
    """New people in `span`: pre-orders made plus downloads, minus the pre-orders fulfilled at a release inside
    it (they're downloads that day, and were counted as pre-orders when made). Per `key` (country) if given."""
    release = release_day(sales)
    out = {}
    for r in sales:
        group = r[key] if key else None
        units = r["units"] - (r.get("cancelled") or 0) if r["kind"] == "preorder" else r["units"]
        if r["kind"] in ("preorder", "download") and span[0] <= r["day"] <= span[1]:
            out[group] = out.get(group, 0) + units
        # A pre-order made before the release became one of the release's downloads.
        if r["kind"] == "preorder" and release and r["day"] < release and span[0] <= release <= span[1]:
            out[group] = out.get(group, 0) - units
    return out if key else out.get(None, 0)


def funnel(engagement_rows, sales, span):
    impressions = sum(r["impressions"] for r in engagement_rows)
    page_views = sum(r["page_views"] for r in engagement_rows)
    get_taps = sum(r["get_taps"] for r in engagement_rows)
    got = acquired(sales, span)
    return {"impressions": impressions, "page_views": page_views, "get_taps": get_taps, "acquired": got,
            "view_rate": rate(page_views, impressions), "tap_rate": rate(get_taps, page_views),
            "conversion": rate(got, page_views)}


def grouped(rows, key, fields):
    out = {}
    for row in rows:
        entry = out.setdefault(row[key], {f: 0 for f in fields})
        for f in fields:
            entry[f] += row.get(f) or 0
    return out


def build(days, by_source, by_country, sales, ranks, popularity, ratings, reviews, last_change=None, today=None,
          demand=None, downloads=None, campaigns=None, thresholds=None):
    """Sections and actions for the `days` days ending at the latest day with data.

    by_source / by_country: engagement rows (day, source|country, impressions, page_views, get_taps);
    sales: (day, kind, country, units); ranks: (day, term, country, rank, depth); popularity: (term, country,
    period, popularity); ratings: (day, country, count, average) for the app; reviews: the app's (day, country,
    rating, title, body); last_change: an impact.impact() result or None; downloads: Analytics' downloads per
    day and source (new, preorders, restores); campaigns: per day and campaign, page views and new downloads;
    thresholds: overrides of THRESHOLDS."""
    limit = {**THRESHOLDS, **(thresholds or {})}
    # The period ends at the latest day Analytics has: it comes 1–2 days late, sales a day late, ranks the same
    # day. Ending at the freshest data would compare today's page views with downloads not reported yet.
    analytics_days = [r["day"] for r in by_source if r.get("day")]
    dated = analytics_days or [r["day"] for r in sales + ranks if r.get("day")]
    last = max(dated) if dated else (today or dt.date.today()).isoformat()
    now, before = window(days, last)
    report = {"period": {"from": now[0], "to": now[1], "before": before,
                         "ranksTo": max((r["day"] for r in ranks), default=None)}, "actions": []}
    act = lambda priority, kind, text, **data: report["actions"].append(
        {"priority": priority, "kind": kind, "text": text, **data})

    # The funnel, overall and per source and country.
    sales_now = within(sales, now)
    current, previous = funnel(within(by_source, now), sales, now), funnel(within(by_source, before), sales, before)
    report["funnel"] = {"now": current, "before": previous,
                        "change": {k: change(current[k], previous[k]) for k in ("impressions", "page_views", "get_taps", "acquired")}}
    fields = ("impressions", "page_views", "get_taps")
    sources_now, sources_before = grouped(within(by_source, now), "source", fields), grouped(within(by_source, before), "source", fields)
    # Page views per impression only means something for search: browse, referrers and the web bring page
    # views from places that count no impression (an editorial story, a shared link).
    # New downloads per source, from Analytics (pre-orders fulfilled at release aren't new: they came before).
    got_by_source = grouped(within(downloads or [], now), "source", ("new", "preorders", "restores"))
    report["sources"] = [{"source": s, **v,
                          "view_rate": rate(v["page_views"], v["impressions"]) if s == "App Store search" else None,
                          "downloads": got_by_source.get(s, {}).get("new", 0),
                          "before": sources_before.get(s)} for s, v in sorted(sources_now.items(), key=lambda kv: -kv[1]["impressions"])]
    # Campaigns (an App Store link's ct=), from the detailed reports: only those over Apple's five-people floor.
    named = [r for r in within(campaigns or [], now) if r.get("campaign")]
    report["campaigns"] = sorted(({"campaign": c, **v} for c, v in grouped(named, "campaign", ("page_views", "downloads")).items()),
                                 key=lambda r: (-r["downloads"], -r["page_views"]))
    countries_now, countries_before = grouped(within(by_country, now), "country", fields), grouped(within(by_country, before), "country", fields)
    got = acquired(sales, now, "country")
    report["countries"] = sorted(({"country": c, **v, "acquired": got.get(c, 0),
                                   "before": countries_before.get(c)} for c, v in countries_now.items()),
                                 key=lambda r: (-r["acquired"], -r["page_views"], -r["impressions"]))[:10]

    search = sources_now.get("App Store search")
    if search and search["impressions"] >= limit["min_impressions"]:
        view_rate = search["page_views"] / search["impressions"]
        if view_rate < limit["low_search_view_rate"]:
            act(2, "search-first-look", f"In search, {search['impressions']} impressions became {search['page_views']} page views "
                f"({view_rate:.0%}): the first look in results (icon, name, subtitle, first screenshots) isn't convincing.",
                impressions=search["impressions"], page_views=search["page_views"])
    if current["page_views"] >= limit["min_page_views"] and current["conversion"] is not None and current["conversion"] < limit["low_page_conversion"]:
        act(2, "page-conversion", f"{current['page_views']} page views became {current['acquired']} pre-orders or downloads "
            f"({current['conversion']:.0%}): the page (screenshots, description, ratings) loses people.",
            page_views=current["page_views"], acquired=current["acquired"])
    for name, groups_now, groups_before in (("source", sources_now, sources_before), ("country", countries_now, countries_before)):
        for key, earlier in groups_before.items():
            if earlier["impressions"] < limit["min_impressions"]:
                continue
            later = groups_now.get(key, {"impressions": 0, "page_views": 0})
            drop = change(later["impressions"], earlier["impressions"])
            if drop is not None and drop <= -limit["drop"]:
                act(3, f"{name}-drop", f"Impressions from {key} fell {abs(drop):.0%} ({earlier['impressions']} → {later['impressions']}).",
                    **{name: key}, before=earlier["impressions"], after=later["impressions"], drop=drop)
    if current["impressions"] < limit["min_impressions"]:
        report["note"] = (f"Only {current['impressions']} impressions in the period: rates are shown but not judged "
                          f"(rules start at {limit['min_impressions']} impressions and {limit['min_page_views']} page views).")

    # Search terms: what entered or left, the biggest moves, popular terms where the app is absent.
    def ranks_on(day):
        return {(r["term"], r["country"]): r for r in ranks if r["day"] == day}
    # Ranks are read the same morning: compared from the period's first day up to the latest one there is.
    rank_days = sorted({r["day"] for r in ranks if r["day"] >= now[0]})
    terms = {"entered": [], "left": [], "moved": [], "absentPopular": [], "unlistedUnranked": []}
    if rank_days:
        first, last_day = ranks_on(rank_days[0]), ranks_on(rank_days[-1])
        for key, row in last_day.items():
            start = first.get(key)
            if not start:
                continue
            a, b = start["rank"], row["rank"]
            label = {"term": key[0], "country": key[1], "from": a, "to": b}
            if a is None and b is not None:
                terms["entered"].append(label)
            elif a is not None and b is None:
                terms["left"].append(label)
            elif a is not None and b is not None and a != b:
                terms["moved"].append({**label, "by": a - b})
        terms["moved"].sort(key=lambda t: -abs(t["by"]))
        terms["moved"] = terms["moved"][:8]
        latest_pop = {}
        for p in popularity:
            key = (p["term"], p["country"])
            if p["period"] >= latest_pop.get(key, {}).get("period", ""):
                latest_pop[key] = p
        listed = {key for key in latest_pop}
        for key, row in last_day.items():
            pop = latest_pop.get(key)
            if row["rank"] is None and pop and (pop["popularity"] or 0) >= limit["popular"]:
                terms["absentPopular"].append({"term": key[0], "country": key[1], "popularity": pop["popularity"]})
            # A term Apple doesn't list but the autocomplete suggests is searched: not weak, only unmeasured.
            if row["rank"] is None and key not in listed and not (demand or {}).get(key, {}).get("estimate"):
                terms["unlistedUnranked"].append({"term": key[0], "country": key[1]})
    report["terms"] = terms
    if terms["absentPopular"]:
        top = sorted(terms["absentPopular"], key=lambda t: -t["popularity"])[:5]
        act(3, "popular-absent", "Popular searches where the app isn't in the results: "
            + ", ".join(f"{t['term']} ({t['country']}, {t['popularity']})" for t in top)
            + ". Put the strongest in the name or subtitle, or drop those the app can't win.", terms=top)
    if len(terms["unlistedUnranked"]) >= 5:
        act(4, "weak-keywords", f"{len(terms['unlistedUnranked'])} tracked terms are below Apple's popularity list, not "
            "suggested by the App Store's autocomplete, and "
            "the app isn't in their results: their room in the keywords field could go to better words (asco keywords suggest).",
            terms=terms["unlistedUnranked"][:10], count=len(terms["unlistedUnranked"]))

    # Ratings and reviews.
    latest_ratings = {}
    for r in sorted(ratings, key=lambda r: r["day"]):
        latest_ratings[r["country"]] = r
    report["ratings"] = list(latest_ratings.values())
    recent = within(reviews, now)
    report["reviews"] = {"new": len(recent),
                         "average": round(sum(r["rating"] or 0 for r in recent) / len(recent), 2) if recent else None,
                         "low": [r for r in recent if (r["rating"] or 0) <= limit["low_rating"]]}
    since = (dt.date.fromisoformat(now[0]) - dt.timedelta(days=limit["unanswered_days"])).isoformat()
    report["reviews"]["unanswered"] = [r for r in reviews if (r["rating"] or 0) <= limit["low_rating"] and not r.get("answered")
                                       and r["day"] >= since and r not in report["reviews"]["low"]]
    downloads = grouped([r for r in sales_now if r["kind"] == "download"], "country", ("units",))
    for country, got_units in downloads.items():
        if country not in latest_ratings:
            continue  # ratings are read only in the app's countries: no count isn't zero
        count = latest_ratings[country]["count"]
        if got_units["units"] >= limit["min_downloads"] and count < limit["few_ratings"]:
            act(3, "few-ratings", f"{got_units['units']} downloads in {country} but {count} ratings: ask for ratings in the app "
                "at a good moment (SKStoreReviewController / RequestReviewAction).", country=country,
                downloads=got_units["units"], ratings=count)
    if report["reviews"]["low"]:
        act(1, "low-reviews", f"{len(report['reviews']['low'])} new review(s) at {limit['low_rating']} stars or less: read them, "
            "answer them (asco reply), and check whether they point at a bug.", reviews=report["reviews"]["low"])
    if report["reviews"]["unanswered"]:
        act(2, "unanswered-low", f"{len(report['reviews']['unanswered'])} older review(s) at {limit['low_rating']} stars or less "
            "still without an answer: an answer shows under the review, and the reviewer can change the rating.",
            reviews=report["reviews"]["unanswered"])

    # The last listing change.
    if last_change:
        window_7 = next((w for w in last_change.get("windows", []) if w["days"] == 7), None)
        report["listing"] = {"day": last_change["day"], "scope": last_change["scope"], "added": last_change.get("added"),
                             "removed": last_change.get("removed"),
                             "visibility": window_7 and {"before": window_7["scoreBefore"], "after": window_7["scoreAfter"],
                                                         "enough": window_7["enough"]}}
    report["actions"].sort(key=lambda a: a["priority"])
    return report
