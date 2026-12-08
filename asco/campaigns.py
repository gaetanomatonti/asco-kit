"""`asco ads`: what Apple Ads knows about an app's paid search, read only (asco/manage.py has the few changes asco can make).

https://developer.apple.com/documentation/apple-ads-platform-api

- **Keyword ideas** (`keyword_ideas()`, POST suggestions/keywords/query): Apple's suggestions for the app, seeded with
  terms. Their `popularity` is relative within one answer (seeded and unseeded answers use different ranges), and
  seeded answers have been seen to ignore the countries asked: cli.cmd_ads joins them with the per-country 1–100
  popularity of search-term-popularity, which is the number to compare.
- **What a term costs** (`target_cpa()`, POST suggestions/target-cpas/query): Apple's target cost per install for a new
  Maximize Conversions campaign, per country (the highest tap-install CPI of the app's category across the countries
  asked, from those with at least 10 installs). A keyword's own price is `suggestedBidAmount` in a keyword report,
  only for keywords already in a campaign: Apple has no bid estimate for a term no campaign holds.
- **Campaigns and reports** (`campaigns()`, `report()`): the app's campaigns with budget and bid strategy, and
  their metrics per campaign, ad group, keyword or search term (spend, impressions, taps, installs, and the rates
  computed here from the sums, so totals stay right). Search terms with fewer than 10 impressions come back without
  their text but with their spend: kept in totals, never given to a visible term.
- **Impression share** (`impression_share()`): for each search term, the bucket (low–high) of the paid impressions
  the app's ads got, its rank among advertisers and the term's 1–5 popularity. A share, not an organic rank.
- **Paid and organic side by side** (`overlap()`): search terms that bring installs through ads against where the
  app ranks for them without paying, with what that suggests for the listing.

Money stays in the ad account's currency; amounts are Apple's decimal strings turned into floats for the sums.
"""
import datetime as dt

from . import ads, suggest

APP = "APPSTORE_APP"
KINDS = {"campaigns": "campaigns", "adgroups": "adgroups", "keywords": "keywords", "terms": "searchterms"}
SUPPRESSED = "(fewer than 10 impressions)"
# overlap(): what makes a term worth a word. A term needs MIN_INSTALLS paid installs before it says anything about
# the listing; TOP organic places are where paying for the same search mostly buys installs the app would get anyway.
MIN_INSTALLS = 2
TOP = 3
FIRST_PAGE = 10
NO_INSTALL_TAPS = 20


def app_filters(app_id):
    """Suggestion endpoints want every value as an array of strings, even with EQUALS."""
    return [{"field": "promotedObjectId", "operator": "EQUALS", "value": [str(app_id)]},
            {"field": "promotedObjectType", "operator": "EQUALS", "value": [APP]}]


def period(days, today=None):
    """(start, end) of the last `days` full days: today's numbers are still coming in."""
    end = (today or dt.date.today()) - dt.timedelta(days=1)
    return end - dt.timedelta(days=max(1, days) - 1), end


# Suggestions

def keyword_ideas(client, app_id, seeds=(), countries=()):
    """[{term, suggested}] of Apple's keyword suggestions, the highest relative popularity first."""
    filters = app_filters(app_id)
    if seeds:
        filters.append({"field": "terms", "operator": "IN", "value": [s.lower() for s in seeds]})
    if countries:
        filters.append({"field": "countriesOrRegions", "operator": "IN", "value": [c.upper() for c in countries]})
    found = {}
    for row in client.query("suggestions/keywords/query", {"filters": filters}, page_size=1000):
        term = " ".join((row.get("text") or "").lower().split())
        if term and (row.get("popularity") or 0) >= (found.get(term) or 0):
            found[term] = row.get("popularity")
    return [{"term": t, "suggested": p} for t, p in sorted(found.items(), key=lambda kv: (-(kv[1] or 0), kv[0]))]


def target_cpa(client, app_id, country):
    """{country, amount, currency, category} of Apple's suggested target CPA in one country; amount None when Apple
    has none (too few installs in the category there)."""
    filters = app_filters(app_id) + [{"field": "countryOrRegion", "operator": "IN", "value": [country.upper()]}]
    result = client.request("POST", "suggestions/target-cpas/query", {"filters": filters}).get("result") or {}
    price = result.get("suggestedTargetCPA") or {}
    return {"country": country.upper(), "amount": amount(price), "currency": price.get("currency"),
            "category": result.get("appCategory")}


# Campaigns

def amount(money):
    value = (money or {}).get("amount")
    return None if value in (None, "") else float(value)


def campaigns(client, app_id, deleted=False):
    """[{id, name, status, serving, budget, currency, strategy, goal, bid, countries, start, end, reasons}] of the
    campaigns promoting the app."""
    filters = [{"field": "promotedObjectId", "operator": "EQUALS", "value": str(app_id)}]
    rows = []
    for c in client.query("campaigns/query", {"filters": filters, "sorting": [{"field": "id", "order": "ASC"}]},
                          page_size=1000):
        if c.get("deleted") and not deleted:  # Apple leaves them out unless asked; kept out here either way
            continue
        budget = (c.get("dailyBudget") or {}).get("value") or {}  # {value: Money}
        strategy = c.get("bidStrategy") or {}
        countries = ((c.get("targeting") or {}).get("countryOrRegion") or {})
        rows.append({
            "id": c.get("id"), "name": c.get("name"), "status": c.get("status"),
            "serving": c.get("displayStatus") or c.get("systemStatus"),
            "budget": amount(budget), "currency": (budget or {}).get("currency"),
            "strategy": strategy.get("bidStrategyType"),
            "goal": strategy.get("bidStrategyGoal"), "bid": amount(strategy.get("bid")),
            "countries": countries.get("include") if isinstance(countries, dict) else countries,
            "start": (c.get("startTime") or "")[:10], "end": (c.get("endTime") or "")[:10] or None,
            "reasons": [*(c.get("systemStatusReasons") or ()), *(c.get("systemStatusLimitingReasons") or ())]})
    return rows


def report(client, kind, start, end, campaign_id=None, by_country=False):
    """Apple's report rows for one `kind` (KINDS) over [start, end], in the ad account's time zone. Campaign
    reports cover the whole account (asco keeps the app's own); the others need one campaign."""
    filters = [{"field": "campaignId", "operator": "EQUALS", "value": int(campaign_id)}] if campaign_id else []
    body = {"timeRange": {"start": start.isoformat(), "end": end.isoformat(), "timeZone": "ORTZ"},
            "filters": filters, "sorting": [{"field": "localSpend", "order": "DESC"}]}
    if by_country:
        body["groupBy"] = ["countryOrRegion"]
    elif kind != "terms":  # search-term reports don't take EMPTY_METRICS, and a groupBy can't have it
        body["options"] = {"includeRows": ["EMPTY_METRICS"]}
    return client.query(f"reports/apps/{KINDS[kind]}/query", body)


def metrics(m):
    """The counts of one report row's metrics, and its spend as a float. Missing counts stay None: unknown, not 0."""
    m = m or {}
    installs = m.get("totalInstalls") if m.get("totalInstalls") is not None else m.get("tapInstalls")
    return {"impressions": m.get("impressions"), "taps": m.get("taps"), "installs": installs,
            "newDownloads": m.get("totalNewDownloads"), "spend": amount(m.get("localSpend")),
            "currency": (m.get("localSpend") or {}).get("currency")}


def rates(row):
    """ttr, cpt, cpi and installRate from a row's sums (Apple's averages don't add up across rows)."""
    def ratio(a, b):
        return round(a / b, 4) if a is not None and b else None
    spend = row.get("spend")
    return {**row, "ttr": ratio(row.get("taps"), row.get("impressions")), "cpt": ratio(spend, row.get("taps")),
            "cpi": ratio(spend, row.get("installs")), "installRate": ratio(row.get("installs"), row.get("taps"))}


def total(rows):
    """The sums of rows' metrics, with their rates."""
    out = {"impressions": 0, "taps": 0, "installs": 0, "newDownloads": 0, "spend": 0.0, "currency": None}
    for row in rows:
        for key in ("impressions", "taps", "installs", "newDownloads", "spend"):
            out[key] += row.get(key) or 0
        out["currency"] = out["currency"] or row.get("currency")
    out["spend"] = round(out["spend"], 2)
    return rates(out)


def campaign_rows(rows, app_id):
    """The app's campaigns in a campaigns report: [{id, name, serving, country?, …metrics}]."""
    out = []
    for row in rows:
        meta = row.get("metadata") or {}
        if str(meta.get("promotedObjectId") or app_id) != str(app_id):
            continue
        out.append(rates({"id": meta.get("id"), "name": meta.get("name"),
                          "serving": meta.get("displayStatus") or meta.get("status"),
                          "country": meta.get("countryOrRegion"), **metrics(row.get("totalMetrics"))}))
    return out


def adgroup_rows(rows):
    out = []
    for row in rows:
        meta = row.get("metadata") or {}
        out.append(rates({"id": meta.get("id") or meta.get("adGroupId"), "adGroup": meta.get("name"),
                          "serving": meta.get("displayStatus") or meta.get("status"),
                          "country": meta.get("countryOrRegion"), **metrics(row.get("totalMetrics"))}))
    return out


def keyword_rows(rows):
    """[{id, keyword, match, adGroup, serving, bid, suggestedBid, country?, …metrics}]: suggestedBid is Apple's bid
    recommendation for the keyword (what a competitive bid costs), when it has one."""
    out = []
    for row in rows:
        meta = row.get("metadata") or {}
        advice = ((row.get("insights") or {}).get("bidRecommendation") or {}).get("suggestedBidAmount")
        out.append(rates({"id": meta.get("id"), "keyword": meta.get("text"), "match": meta.get("matchType"),
                          "adGroup": (meta.get("adGroup") or {}).get("name"),
                          "serving": meta.get("displayStatus") or meta.get("status"), "bid": amount(meta.get("bid")),
                          "suggestedBid": advice, "country": meta.get("countryOrRegion"),
                          **metrics(row.get("totalMetrics"))}))
    return out


def term_rows(rows):
    """[{term, source, keyword, match, adGroup, country?, …metrics}]; a term Apple hides is SUPPRESSED, with its spend."""
    out = []
    for row in rows:
        meta = row.get("metadata") or {}
        keyword = meta.get("keyword") or {}
        out.append(rates({"term": meta.get("searchTermText") or SUPPRESSED, "source": meta.get("searchTermSource"),
                          "keyword": keyword.get("text"), "match": keyword.get("matchType"),
                          "adGroup": (meta.get("adGroup") or {}).get("name"), "country": meta.get("countryOrRegion"),
                          **metrics(row.get("totalMetrics"))}))
    return out


SHAPES = {"adgroups": adgroup_rows, "keywords": keyword_rows, "terms": term_rows}


# Impression share

def impression_share(client, app_id, countries=(), weeks=4, today=None, terms=()):
    """[{week, term, country, low, high, rank, popularity}] for the last `weeks` published weeks (at most four)."""
    _, end = ads.last_week(today=today)
    start = end - dt.timedelta(days=7 * max(1, min(weeks, 4)) - 1)
    filters = [{"field": "promotedObjectId", "operator": "IN", "value": [str(app_id)]}]
    if countries:
        filters.append({"field": "countryOrRegion", "operator": "IN", "value": [c.upper() for c in countries]})
    if terms:
        filters.append({"field": "searchTerm", "operator": "IN", "value": [t.lower() for t in terms]})
    rows = client.query("insights/apps/impression-share/query", {
        "timeRange": {"start": start.isoformat(), "end": end.isoformat(), "granularity": "WEEKLY_SUN_SAT",
                      "timeZone": "UTC"}, "filters": filters})
    return sorted(({"week": r.get("week") or r.get("day"), "term": r.get("searchTerm") or SUPPRESSED,
                    "country": r.get("countryOrRegion"), "low": r.get("lowImpressionShare"),
                    "high": r.get("highImpressionShare"), "rank": r.get("rank"),
                    "popularity": r.get("searchPopularity1to5")} for r in rows),
                  key=lambda r: (r["week"] or "", r["country"] or "", -(r["high"] or 0), r["term"]))


# Paid and organic

def merge_terms(rows):
    """Search term rows from several campaigns and keywords, summed per (term, country)."""
    merged = {}
    for row in rows:
        if row["term"] == SUPPRESSED:
            continue
        key = (row["term"].lower(), row.get("country"))
        entry = merged.setdefault(key, {"term": key[0], "country": key[1], "keywords": set(), "rows": []})
        entry["rows"].append(row)
        if row.get("keyword"):
            entry["keywords"].add(row["keyword"])
    return [{"term": e["term"], "country": e["country"], "keywords": ",".join(sorted(e["keywords"])),
             **{k: v for k, v in total(e["rows"]).items()}} for e in merged.values()]


def verdict(row):
    """What a term's paid and organic numbers say for the listing, or None when they say nothing yet."""
    rank, installs, taps = row.get("organic"), row.get("installs") or 0, row.get("taps") or 0
    if rank is not None and rank <= TOP and (row.get("spend") or 0) > 0:
        return f"organic #{rank}: paying for this search mostly buys installs it would get anyway; try a lower bid"
    if installs >= MIN_INSTALLS and not row.get("covered"):
        return "converts in ads and the listing lacks its words: add them (keywords field, subtitle)"
    if installs >= MIN_INSTALLS and (rank is None or rank > FIRST_PAGE):
        return ("converts in ads but the app isn't on the first results organically: "
                + ("not tracked, `asco keywords add` it" if not row.get("tracked") else "worth a place in the name or subtitle"))
    if taps >= NO_INSTALL_TAPS and installs == 0:
        return "taps without installs: the page doesn't convince for this search (screenshots, a custom product page)"
    return None


def overlap(terms, organic, listing_words, tracked):
    """terms: merge_terms() rows; organic: {(term, country): rank or None}; listing_words: {country: words};
    tracked: {country: terms} → each with organic, covered, tracked and verdict, the ones with a verdict first."""
    out = []
    for row in terms:
        country = row.get("country")
        # A report not split by country is held against every country's words.
        words = listing_words.get(country) or set().union(*listing_words.values(), set())
        entry = {**row, "organic": organic.get((row["term"], country)),
                 "covered": suggest.covered(row["term"], words),
                 "tracked": row["term"] in {t.lower() for t in tracked.get(country, ())}}
        entry["verdict"] = verdict(entry)
        out.append(entry)
    return sorted(out, key=lambda r: (r["verdict"] is None, -(r.get("installs") or 0), -(r.get("spend") or 0), r["term"]))
