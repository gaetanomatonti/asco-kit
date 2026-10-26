"""What a listing change did: a visibility score per day, and the days before a change against the days after.

The visibility score is asco-kit's own estimate, not Apple's: for one app, country and day,

    score = 100 × Σ popularity(term) × weight(rank) / Σ popularity(term)

over the app's tracked terms in that country. weight(rank) is 1/√rank inside the results read (1 at the
top, .5 at 4th, .1 at 100th) and 0 past them. popularity is the term's Apple Ads score for the latest
week published by that day (the highest among genres); a term Apple doesn't list counts 1, the bottom of
its scale. 100 would be first for every term; demand decides which places matter.
"""
import datetime as dt
import math

from . import check, history

WINDOWS = (7, 14)


def weight(rank):
    return 1 / math.sqrt(rank) if rank else 0.0


def popularity_on(popularity_rows):
    """A function (term, country, day) → the term's popularity in the latest week begun by that day."""
    weeks = {}
    for row in popularity_rows:
        key = (row["term"], row["country"])
        weeks.setdefault(key, {})
        weeks[key][row["period"]] = max(weeks[key].get(row["period"]) or 0, row["popularity"] or 0)
    def lookup(term, country, day):
        known = weeks.get((term, country))
        if not known:
            return 1
        begun = [week for week in known if week <= day]
        return known[max(begun)] if begun else 1
    return lookup


def scores(rank_rows, popularity_rows):
    """[{country, day, score, terms}] for one app's rank rows."""
    lookup = popularity_on(popularity_rows)
    days = {}
    for row in rank_rows:
        days.setdefault((row["country"], row["day"]), []).append(row)
    out = []
    for (country, day), rows in sorted(days.items()):
        demand = [lookup(r["term"], country, day) for r in rows]
        total = sum(demand)
        seen = sum(d * weight(r["rank"]) for d, r in zip(demand, rows))
        out.append({"country": country, "day": day, "score": round(100 * seen / total, 2) if total else 0.0,
                    "terms": len(rows)})
    return out


def changes(listing_rows):
    """Every snapshot that follows another in its scope, as a change: its day, what each field was and
    became, and the terms the change added and removed. The first snapshot of a scope is where the history
    starts, not a change. Which countries a change reaches is locales.reached()'s."""
    out = []
    by_scope = {}
    for row in sorted(listing_rows, key=lambda r: (r["app_id"], r["scope"], r["first_seen"])):
        by_scope.setdefault((row["app_id"], row["scope"]), []).append(row)
    for (app_id, scope), rows in by_scope.items():
        for before, after in zip(rows, rows[1:]):
            fields = {f: {"before": before[f], "after": after[f]} for f in history.LISTING_FIELDS if before[f] != after[f]}
            added, removed = set(), set()
            # Words, not the keyword field's entries: Apple combines words across name, subtitle and keywords, so
            # "bake" → "pasta bake" adds nothing when "pasta" was already there.
            for field in ("name", "subtitle", "keywords"):
                old, new = set(check.words(before[field])), set(check.words(after[field]))
                added |= new - old
                removed |= old - new
            out.append({"appId": app_id, "scope": scope, "day": after["first_seen"],
                        "lastSeenBefore": before["last_seen"], "fields": fields,
                        "added": sorted(added - removed), "removed": sorted(removed - added)})
    return sorted(out, key=lambda c: (c["day"], c["scope"]))


def mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def impact(change, rank_rows, popularity_rows, windows=WINDOWS):
    """For one change in one country (`change["country"]`): per window of N days, the score and each term's rank,
    before (the N days up to the day before) against after (the day and the N-1 after). `enough` is False while fewer than N days
    after are recorded: the numbers so far, not a verdict."""
    country, day = change["country"], dt.date.fromisoformat(change["day"])
    rows = [r for r in rank_rows if r["country"] == country]
    daily = {s["day"]: s["score"] for s in scores(rows, popularity_rows)}
    by_term = {}
    for r in rows:
        by_term.setdefault(r["term"], {})[r["day"]] = r["rank"]
    out = []
    for n in windows:
        before = {(day - dt.timedelta(days=i)).isoformat() for i in range(1, n + 1)}
        after = {(day + dt.timedelta(days=i)).isoformat() for i in range(n)}
        days_before, days_after = sorted(d for d in daily if d in before), sorted(d for d in daily if d in after)
        terms = []
        for term, ranks in sorted(by_term.items()):
            ranks_before = [ranks[d] for d in sorted(before) if d in ranks]
            ranks_after = [ranks[d] for d in sorted(after) if d in ranks]
            if not ranks_before and not ranks_after:
                continue
            avg_before, avg_after = mean(ranks_before), mean(ranks_after)
            terms.append({"term": term, "before": avg_before, "after": avg_after,
                          "rankedBefore": sum(r is not None for r in ranks_before), "daysBefore": len(ranks_before),
                          "rankedAfter": sum(r is not None for r in ranks_after), "daysAfter": len(ranks_after),
                          "moved": None if avg_before is None or avg_after is None else round(avg_before - avg_after, 2)})
        score_before, score_after = mean(daily[d] for d in days_before), mean(daily[d] for d in days_after)
        # A term with no place on one side has no movement to measure, yet entering or leaving the results is
        # the biggest move there is: listed apart.
        entered = [t["term"] for t in terms if t["daysBefore"] and not t["rankedBefore"] and t["rankedAfter"]]
        left = [t["term"] for t in terms if t["daysAfter"] and t["rankedBefore"] and not t["rankedAfter"]]
        out.append({"days": n, "daysBefore": len(days_before), "daysAfter": len(days_after),
                    "enough": len(days_before) == n and len(days_after) == n,
                    "scoreBefore": score_before, "scoreAfter": score_after,
                    "scoreChange": None if score_before is None or score_after is None else round(score_after - score_before, 2),
                    "entered": entered, "left": left, "terms": terms})
    return {**change, "windows": out}
