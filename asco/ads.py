"""Apple Ads Platform API, read only: search term popularity and the other insights, keyword suggestions, campaigns
and their reports (asco/campaigns.py shapes those).

https://developer.apple.com/documentation/apple-ads-platform-api

- Sign-in: a client secret (ES256 JWT signed with the account's key, see asco/keys.py) buys an access
  token from appleid.apple.com, valid an hour. The token stays in memory: each run signs in once.
- Every request names the ad account in X-AP-Context.
- Reads only, unless told otherwise: GETs and POSTs to /query endpoints. Anything else is refused here, since
  an API key that can read can also change campaigns and budgets, except the (method, path) pairs a caller
  lists in `allow` (asco/manage.py's, after the person confirmed). Writes are sent once, never retried.
- Paced by the RateLimit-* headers; a 429 waits for Retry-After, doubling up to 16 s.
"""
import datetime as dt
import json
import time

from . import asc, http, keys

API = "https://api.ads.apple.com/v1/"
TOKEN = "https://appleid.apple.com/auth/oauth2/token"
GRANULARITIES = ("WEEKLY_SUN_SAT", "MONTHLY")
POPULARITY_FIELDS = ("rankInGenre", "searchPopularityInGenre", "searchPopularity1to100", "searchPopularity1to5")
PAGE = 5000


class WriteRefused(RuntimeError):
    pass


def client_secret(account, now):
    return keys.sign(account, {"kid": account["key_id"]}, {
        "sub": account["client_id"], "iss": account["team_id"], "aud": "https://appleid.apple.com",
        "iat": now, "exp": now + 3600})


def last_week(today=None, now=None):
    """(start, end) of the last Sunday-to-Saturday week Apple has published: it refreshes weekly data
    on Mondays at 07:00 UTC."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = today or now.date()
    end = today - dt.timedelta(days=(today.weekday() - 5) % 7 or 7)  # the last Saturday before today
    published = end + dt.timedelta(days=2)  # the Monday after it
    if today < published or (today == published and now.hour < 7):
        end -= dt.timedelta(days=7)
    return end - dt.timedelta(days=6), end


def last_month(today=None):
    """(first, last day) of the last month Apple has published: monthly data arrives on the 5th."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    first_of_this = today.replace(day=1)
    end = first_of_this - dt.timedelta(days=1)
    if today.day < 5:
        end = end.replace(day=1) - dt.timedelta(days=1)
    return end.replace(day=1), end


class Ads:
    def __init__(self, account, opener=None, sleep=time.sleep, clock=time.time, allow=()):
        self.account, self.allow = account, allow
        self.opener = opener or http.default_opener()
        self.sleep, self.clock = sleep, clock
        self.token = None

    # Sign-in

    def access_token(self):
        now = int(self.clock())
        if self.token and self.token["expires_at"] - 60 > now:
            return self.token["access_token"]
        response = http.call(self.opener, "POST", TOKEN, headers={"Host": "appleid.apple.com"}, form={
            "grant_type": "client_credentials", "client_id": self.account["client_id"],
            "client_secret": client_secret(self.account, now), "scope": "searchadsorg"})
        if response.status != 200 or "access_token" not in response.body:
            raise RuntimeError(f"Apple Ads sign-in failed ({response.status}): {response.body.get('error', response.body)}")
        self.token = {"access_token": response.body["access_token"],
                      "expires_at": now + int(response.body.get("expires_in", 3600))}
        return self.token["access_token"]

    # Requests

    def request(self, method, path, body=None):
        reads = method == "GET" or (method == "POST" and path.rstrip("/").endswith("/query"))
        if not reads and not asc.allowed(self.allow, method, path.strip("/")):
            raise WriteRefused(f"{method} {path}: asco-kit only reads from Apple Ads")
        wait, refreshed = 2, False
        for _ in range(6 if reads else 1):
            response = http.call(self.opener, method, API + path.lstrip("/"), json_body=body, headers={
                "Authorization": f"Bearer {self.access_token()}",
                "X-AP-Context": f"adAccountId={self.account['account_id']}"})
            if response.status == 401 and not refreshed:
                self.token, refreshed = None, True
                continue
            if response.status == 429:
                self.sleep(float(response.header("Retry-After") or response.header("RateLimit-Reset") or wait))
                wait = min(wait * 2, 16)
                continue
            if response.status not in ((200,) if reads else (200, 201)):
                raise RuntimeError(f"{method} {path}: {response.status} {describe(response.body)}")
            if response.header("RateLimit-Remaining") == "0":
                self.sleep(float(response.header("RateLimit-Reset") or 1))
            return response.body
        raise RuntimeError(f"{method} {path}: " + ("still rate limited after several waits" if reads else
                                                   "not sent (rate limited or signed out); nothing was changed"))

    def query(self, path, body, page_size=None):
        """Every row of a /query endpoint, page after page. Reports keep theirs in result.rows, resources and
        suggestions in result itself."""
        rows, offset, size = [], 0, min(page_size or PAGE, PAGE)
        while True:
            page = self.request("POST", path, {**body, "pagination": {"offset": offset, "pageSize": size}})
            result = page.get("result") or {}
            batch = result.get("rows", []) if isinstance(result, dict) else result
            rows += batch
            total = (page.get("pagination") or {}).get("totalCount")
            offset += len(batch)
            if not batch or len(batch) < size or (total is not None and offset >= total):
                return rows

    # Insights

    def popularity(self, countries, terms=None, genre=None, granularity="WEEKLY_SUN_SAT", period=None,
                   top=None, contains=None):
        """Rows of search term popularity: per term, country, genre and week (or month), with the 1–100 and
        1–5 scores and the term's rank by volume in its genre. Apple lists only terms with enough searches
        in a genre: a term missing isn't a term nobody searches."""
        if granularity not in GRANULARITIES:
            raise RuntimeError(f"granularity is one of {', '.join(GRANULARITIES)}")
        start, end = period or (last_week() if granularity == "WEEKLY_SUN_SAT" else last_month())
        filters = [{"field": "countryOrRegion", "operator": "IN", "value": [c.upper() for c in countries]}]
        if terms:
            filters.append({"field": "searchTerm", "operator": "IN", "value": [t.lower() for t in terms]})
        if contains:
            filters.append({"field": "searchTerm", "operator": "CONTAINS", "value": contains.lower()})
        if genre:
            filters.append({"field": "genre", "operator": "EQUALS", "value": genre})
        if top:
            filters.append({"field": "rankInGenre", "operator": "LESS_THAN_OR_EQUAL_TO", "value": top})
        return self.query("insights/apps/search-term-popularity/query", {
            "timeRange": {"start": start.isoformat(), "end": end.isoformat(), "granularity": granularity,
                          "timeZone": "UTC"},
            "fields": list(POPULARITY_FIELDS), "filters": filters,
            "sorting": [{"field": "searchPopularity1to100", "order": "DESC"}]})

def describe(body):
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        errors = error.get("errors")
        if errors:
            return "; ".join(f"{e.get('messageCode', '')} {e.get('message', '')} {e.get('field', '')}".strip() for e in errors)
        return error.get("message") or json.dumps(error)
    if isinstance(body, dict) and isinstance(body.get("details"), list):  # {code, details: [{code, message}]}
        return f"{body.get('code', '')} " + "; ".join(str(d.get("message") or d.get("code")) for d in body["details"])
    return json.dumps(body)[:300]
