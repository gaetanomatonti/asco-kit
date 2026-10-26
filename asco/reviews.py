"""Ratings and reviews, the app's and its competitors', per country.

- **Ratings** (count and average per country) come from the same iTunes Lookup `track` already makes for
  listings: recorded daily, for the app and its competitors, at no extra call.
- **The app's reviews** come from App Store Connect (`customerReviews`, any reading key), every territory.
- **Competitors' reviews** come from the App Store's public feed, per country, 50 a page, newest first
  (`/rss/customerreviews/page=N/id=…/sortBy=mostRecent/json`). App Store Connect refuses them (403).

Reviewers' nicknames are never kept: the words and the rating are what matter here.

**Answers** (`reply()`): App Store Connect's `customerReviewResponses`, one per review; a new one replaces the old.
Only the App Manager key sends them (Customer Support or Admin could too; asco-kit keeps no such key), and the
client allows that one POST besides the listing (asc.REVIEW_RESPONSES).
"""
from . import http
from .asc import errors, pages

FEED = "https://itunes.apple.com/{country}/rss/customerreviews/page={page}/id={app}/sortBy=mostRecent/json"
# App Store Connect gives territories as ISO 3166-1 alpha-3; everything else here is alpha-2 (ISO's table,
# and Kosovo's XKS, which App Store Connect uses).
ALPHA2 = {"AFG": "AF", "ALA": "AX", "ALB": "AL", "DZA": "DZ", "ASM": "AS", "AND": "AD", "AGO": "AO", "AIA":
          "AI", "ATA": "AQ", "ATG": "AG", "ARG": "AR", "ARM": "AM", "ABW": "AW", "AUS": "AU", "AUT": "AT",
          "AZE": "AZ", "BHS": "BS", "BHR": "BH", "BGD": "BD", "BRB": "BB", "BLR": "BY", "BEL": "BE", "BLZ":
          "BZ", "BEN": "BJ", "BMU": "BM", "BTN": "BT", "BOL": "BO", "BES": "BQ", "BIH": "BA", "BWA": "BW",
          "BVT": "BV", "BRA": "BR", "IOT": "IO", "BRN": "BN", "BGR": "BG", "BFA": "BF", "BDI": "BI", "CPV":
          "CV", "KHM": "KH", "CMR": "CM", "CAN": "CA", "CYM": "KY", "CAF": "CF", "TCD": "TD", "CHL": "CL",
          "CHN": "CN", "CXR": "CX", "CCK": "CC", "COL": "CO", "COM": "KM", "COG": "CG", "COD": "CD", "COK":
          "CK", "CRI": "CR", "CIV": "CI", "HRV": "HR", "CUB": "CU", "CUW": "CW", "CYP": "CY", "CZE": "CZ",
          "DNK": "DK", "DJI": "DJ", "DMA": "DM", "DOM": "DO", "ECU": "EC", "EGY": "EG", "SLV": "SV", "GNQ":
          "GQ", "ERI": "ER", "EST": "EE", "SWZ": "SZ", "ETH": "ET", "FLK": "FK", "FRO": "FO", "FJI": "FJ",
          "FIN": "FI", "FRA": "FR", "GUF": "GF", "PYF": "PF", "ATF": "TF", "GAB": "GA", "GMB": "GM", "GEO":
          "GE", "DEU": "DE", "GHA": "GH", "GIB": "GI", "GRC": "GR", "GRL": "GL", "GRD": "GD", "GLP": "GP",
          "GUM": "GU", "GTM": "GT", "GGY": "GG", "GIN": "GN", "GNB": "GW", "GUY": "GY", "HTI": "HT", "HMD":
          "HM", "VAT": "VA", "HND": "HN", "HKG": "HK", "HUN": "HU", "ISL": "IS", "IND": "IN", "IDN": "ID",
          "IRN": "IR", "IRQ": "IQ", "IRL": "IE", "IMN": "IM", "ISR": "IL", "ITA": "IT", "JAM": "JM", "JPN":
          "JP", "JEY": "JE", "JOR": "JO", "KAZ": "KZ", "KEN": "KE", "KIR": "KI", "PRK": "KP", "KOR": "KR",
          "KWT": "KW", "KGZ": "KG", "LAO": "LA", "LVA": "LV", "LBN": "LB", "LSO": "LS", "LBR": "LR", "LBY":
          "LY", "LIE": "LI", "LTU": "LT", "LUX": "LU", "MAC": "MO", "MDG": "MG", "MWI": "MW", "MYS": "MY",
          "MDV": "MV", "MLI": "ML", "MLT": "MT", "MHL": "MH", "MTQ": "MQ", "MRT": "MR", "MUS": "MU", "MYT":
          "YT", "MEX": "MX", "FSM": "FM", "MDA": "MD", "MCO": "MC", "MNG": "MN", "MNE": "ME", "MSR": "MS",
          "MAR": "MA", "MOZ": "MZ", "MMR": "MM", "NAM": "NA", "NRU": "NR", "NPL": "NP", "NLD": "NL", "NCL":
          "NC", "NZL": "NZ", "NIC": "NI", "NER": "NE", "NGA": "NG", "NIU": "NU", "NFK": "NF", "MKD": "MK",
          "MNP": "MP", "NOR": "NO", "OMN": "OM", "PAK": "PK", "PLW": "PW", "PSE": "PS", "PAN": "PA", "PNG":
          "PG", "PRY": "PY", "PER": "PE", "PHL": "PH", "PCN": "PN", "POL": "PL", "PRT": "PT", "PRI": "PR",
          "QAT": "QA", "REU": "RE", "ROU": "RO", "RUS": "RU", "RWA": "RW", "BLM": "BL", "SHN": "SH", "KNA":
          "KN", "LCA": "LC", "MAF": "MF", "SPM": "PM", "VCT": "VC", "WSM": "WS", "SMR": "SM", "STP": "ST",
          "SAU": "SA", "SEN": "SN", "SRB": "RS", "SYC": "SC", "SLE": "SL", "SGP": "SG", "SXM": "SX", "SVK":
          "SK", "SVN": "SI", "SLB": "SB", "SOM": "SO", "ZAF": "ZA", "SGS": "GS", "SSD": "SS", "ESP": "ES",
          "LKA": "LK", "SDN": "SD", "SUR": "SR", "SJM": "SJ", "SWE": "SE", "CHE": "CH", "SYR": "SY", "TWN":
          "TW", "TJK": "TJ", "TZA": "TZ", "THA": "TH", "TLS": "TL", "TGO": "TG", "TKL": "TK", "TON": "TO",
          "TTO": "TT", "TUN": "TN", "TUR": "TR", "TKM": "TM", "TCA": "TC", "TUV": "TV", "UGA": "UG", "UKR":
          "UA", "ARE": "AE", "GBR": "GB", "USA": "US", "UMI": "UM", "URY": "UY", "UZB": "UZ", "VUT": "VU",
          "VEN": "VE", "VNM": "VN", "VGB": "VG", "VIR": "VI", "WLF": "WF", "ESH": "EH", "YEM": "YE", "ZMB":
          "ZM", "ZWE": "ZW", "XKS": "XK"}


def own(client, app_id, limit=500):
    """The app's reviews from App Store Connect, newest first: [{id, day, country, rating, title, body, version}]."""
    out = []
    for body in pages(client, f"v1/apps/{app_id}/customerReviews", {
            "sort": "-createdDate", "limit": 200, "include": "response",
            "fields[customerReviews]": "rating,title,body,createdDate,territory,response",
            "fields[customerReviewResponses]": "responseBody,lastModifiedDate,state"}):
        answers = {i["id"]: i["attributes"] for i in body.get("included", []) if i.get("type") == "customerReviewResponses"}
        for item in body.get("data", []):
            a = item["attributes"]
            linked = (((item.get("relationships") or {}).get("response") or {}).get("data") or {}).get("id")
            answer = answers.get(linked)
            out.append({"id": f"asc:{item['id']}", "day": (a.get("createdDate") or "")[:10],
                        "country": ALPHA2.get(a.get("territory"), a.get("territory") or ""),
                        "rating": a.get("rating"), "title": a.get("title") or "", "body": a.get("body") or "",
                        "version": "",
                        "response": {"day": (answer.get("lastModifiedDate") or "")[:10], "state": answer.get("state") or "",
                                     "body": answer.get("responseBody") or ""} if answer else None})
        if len(out) >= limit:
            break
    return out[:limit]


MAX_ANSWER = 5970  # App Store Connect's limit on a response's length


def reply(client, review_id, text, apply=False):
    """Answer one of the app's reviews ("asc:<id>" or the bare id), replacing any earlier answer. Without `apply`,
    only what would be sent: {review, text, sent, state}."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("an empty answer: write the text to send")
    if len(text) > MAX_ANSWER:
        raise RuntimeError(f"the answer is {len(text)} characters, App Store Connect takes {MAX_ANSWER}")
    if review_id.startswith("rss:"):
        raise RuntimeError("that's a competitor's review: only the app's own reviews can be answered")
    review = review_id.removeprefix("asc:")
    result = {"review": f"asc:{review}", "text": text, "sent": False, "state": ""}
    if not apply:
        return result
    status, body = client.call("POST", "v1/customerReviewResponses", body={"data": {
        "type": "customerReviewResponses", "attributes": {"responseBody": text},
        "relationships": {"review": {"data": {"type": "customerReviews", "id": review}}}}})
    if status not in (200, 201):
        raise RuntimeError(f"POST v1/customerReviewResponses: {status} {errors(body)}")
    return {**result, "sent": True, "state": (body.get("data") or {}).get("attributes", {}).get("state", "")}


def public(app_id, country, pages=1, opener=None):
    """Reviews of any app in one country from the App Store's public feed, newest first (50 a page)."""
    opener = opener or http.default_opener()
    out = []
    for page in range(1, pages + 1):
        response = http.call(opener, "GET", FEED.format(country=country.lower(), page=page, app=app_id))
        if response.status != 200:
            break
        entries = (response.body.get("feed") or {}).get("entry") or []
        entries = entries if isinstance(entries, list) else [entries]
        label = lambda entry, key: (entry.get(key) or {}).get("label", "")
        for entry in entries:
            if "im:rating" not in entry:  # the first entry of older feeds describes the app itself
                continue
            out.append({"id": f"rss:{label(entry, 'id')}", "day": label(entry, "updated")[:10],
                        "country": country.upper(), "rating": int(label(entry, "im:rating") or 0),
                        "title": label(entry, "title"), "body": label(entry, "content"),
                        "version": label(entry, "im:version")})
        if len(entries) < 50:
            break
    return out


def ratings(lookup_result, country):
    """{country, count, average} from an iTunes Lookup result."""
    return {"country": country.upper(), "count": lookup_result.get("userRatingCount") or 0,
            "average": round(lookup_result.get("averageUserRating") or 0, 2)}
