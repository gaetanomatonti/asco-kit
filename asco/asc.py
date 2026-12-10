"""App Store Connect: an app's listing texts per locale, live and being prepared.

The client sends only GETs: App Store Connect has no read-only role for keys, so the limit is here. With
`allow`, also exactly the writes listed (LISTING, REVIEW_RESPONSES, BETA_NOTES, BETA_GROUPS, ANALYTICS_REQUESTS,
ASSETS, PACKS, APP_EVENTS, EVENT_REVIEW):
never versions, prices, users or anything else the key's role could change.
"""
import time

from . import http, keys

API = "https://api.appstoreconnect.apple.com/"
INFO_FIELDS = ("name", "subtitle")
VERSION_FIELDS = ("keywords", "promotionalText", "description", "whatsNew")
LIVE = ("READY_FOR_SALE", "READY_FOR_DISTRIBUTION")
EDITABLE = ("PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "INVALID_BINARY")


def token(account, now=None):
    now = int(now if now is not None else time.time())
    return keys.sign(account, {"kid": account["key_id"], "typ": "JWT"}, {
        "iss": account["issuer_id"], "iat": now, "exp": now + 15 * 60, "aud": "appstoreconnect-v1"})


def state_of(item):
    attributes = item["attributes"]
    return attributes.get("appVersionState") or attributes.get("appStoreState") or attributes.get("state")


def errors(body):
    """App Store Connect's JSON:API errors as one line."""
    found = body.get("errors") if isinstance(body, dict) else None
    return "; ".join(": ".join(filter(None, (e.get("title"), e.get("detail")))) for e in found) if found else str(body)[:300]


# The listing's texts per locale (asco/listing.py's apply), with the App Manager key.
LISTING = (("POST", "v1/appInfoLocalizations"), ("PATCH", "v1/appInfoLocalizations/{id}"),
           ("POST", "v1/appStoreVersionLocalizations"), ("PATCH", "v1/appStoreVersionLocalizations/{id}"))
# Answers to the app's reviews (asco/reviews.py's reply), sent with the App Manager key.
REVIEW_RESPONSES = (("POST", "v1/customerReviewResponses"),)
# What a temporary Admin key may do here: create Analytics report requests, nothing else (asco/analytics.py).
ANALYTICS_REQUESTS = (("POST", "v1/analyticsReportRequests"),)
# A TestFlight build's What to Test per locale (asco/testflight.py's notes), with the App Manager key.
BETA_NOTES = (("POST", "v1/betaBuildLocalizations"), ("PATCH", "v1/betaBuildLocalizations/{id}"))
# A TestFlight build for groups of testers, and for Beta App Review when a group is external (testflight.send).
BETA_GROUPS = (("POST", "v1/builds/{id}/relationships/betaGroups"), ("POST", "v1/betaAppReviewSubmissions"))
# The Asset Library (asco/assets.py): upload an image or video, place it on a localization, order a group. Never
# deletes an asset; deletes a placement only to replace its asset. The bytes go to Apple's blob store, outside this client.
ASSETS = (("POST", "v1/appAssetLibraryImages"), ("PATCH", "v1/appAssetLibraryImages/{id}"),
          ("POST", "v1/appAssetLibraryVideos"), ("PATCH", "v1/appAssetLibraryVideos/{id}"),
          ("POST", "v1/appAssetLibraryPlacements"), ("DELETE", "v1/appAssetLibraryPlacements/{id}"),
          ("POST", "v1/appAssetLibraryPlacementOrderingRequests"))
# Apple-hosted asset packs (asco/packs.py): a pack's record, a new version and its archive. Never archives a pack or
# submits a version for review. The bytes go to Apple's blob store, outside this client.
PACKS = (("POST", "v1/backgroundAssets"), ("POST", "v1/backgroundAssetVersions"),
         ("POST", "v1/backgroundAssetUploadFiles"), ("PATCH", "v1/backgroundAssetUploadFiles/{id}"))
# In-app events (asco/events.py): an event and its texts per locale. Never deletes one.
APP_EVENTS = (("POST", "v1/appEvents"), ("PATCH", "v1/appEvents/{id}"),
              ("POST", "v1/appEventLocalizations"), ("PATCH", "v1/appEventLocalizations/{id}"))
# An in-app event to App Review (events.submit): a review submission, the event in it, and sending it. events.submit
# refuses a submission that holds anything else (a version, a custom product page).
EVENT_REVIEW = (("POST", "v1/reviewSubmissions"), ("POST", "v1/reviewSubmissionItems"),
                ("PATCH", "v1/reviewSubmissions/{id}"))


def allowed(allow, method, relative):
    """Whether (method, relative) is one of `allow`'s pairs, where a path's "{id}" stands for any one segment."""
    parts = relative.split("/")
    return any(m == method and len(p.split("/")) == len(parts)
               and all(a in ("{id}", b) and b for a, b in zip(p.split("/"), parts)) for m, p in allow)


def linked(item, name):
    """The ids an item's relationship `name` points to (one or many)."""
    data = ((item.get("relationships") or {}).get(name) or {}).get("data")
    if data is None:
        return []
    return [d["id"] for d in (data if isinstance(data, list) else [data])]


def pages(client, path, params=None):
    """Each page's body of a list, following `links.next`."""
    body = client.get(path, params)
    while True:
        yield body
        following = (body.get("links") or {}).get("next")
        if not following:
            return
        body = client.get(following)


def localizations(client, path, kind, fields):
    """{locale: item} of a localizations list (one page: an app has fewer than 50 locales)."""
    return {item["attributes"]["locale"]: item
            for item in client.get(path, {f"fields[{kind}]": ",".join(("locale",) + fields), "limit": 50})["data"]}


class WriteRefused(RuntimeError):
    pass


class Connect:
    def __init__(self, account, opener=None, sleep=time.sleep, allow=()):
        """`allow`: the (method, path) pairs the key may send besides GETs, "{id}" standing for one id. Signs in here
        (the App Manager key asks for Touch ID now), and again when a long run outlives the token."""
        self.account, self.token, self.signed = account, token(account), time.time()
        self.opener = opener or http.default_opener()
        self.sleep = sleep
        self.allow = allow

    def call(self, method, path, params=None, body=None, expect=None):
        """(status, JSON). GETs are retried on a 5xx; writes never are (a write may have landed). With `expect`,
        any other status raises."""
        relative = path[len(API):] if path.startswith(API) else path.lstrip("/")
        if method != "GET" and not allowed(self.allow, method, relative):
            raise WriteRefused(f"{method} {relative}: asco-kit doesn't send this with this key")
        url = path if path.startswith("https://") else API + relative
        if not url.startswith(API):
            raise RuntimeError(f"{url}: not App Store Connect")
        # App Store Connect answers the odd read with a 500 that the same request then gets through.
        for attempt in range(3 if method == "GET" else 1):
            response = http.call(self.opener, method, url, params, json_body=body,
                                 headers={"Authorization": f"Bearer {self.bearer()}"})
            if response.status < 500:
                break
            self.sleep(2 * (attempt + 1))
        if expect and response.status not in expect:
            raise RuntimeError(f"{method} {relative}: {response.status} {errors(response.body)}")
        return response.status, response.body

    def bearer(self):
        """The token, signed again past 10 of its 15 minutes: the first read of a history can take longer."""
        if time.time() - self.signed > 10 * 60:
            self.token, self.signed = token(self.account), time.time()
        return self.token

    def download(self, path, params=None):
        """(status, bytes or error JSON) for an endpoint that answers a gzipped file (sales reports)."""
        response = http.call(self.opener, "GET", API + path.lstrip("/"), params, raw=True,
                             headers={"Authorization": f"Bearer {self.bearer()}", "Accept": "application/a-gzip"})
        return response.status, response.body

    def get(self, path, params=None):
        return self.call("GET", path, params, expect=(200,))[1]

    def listing(self, app_id, which="newest"):
        """{"version", "state", "primaryLocale", "locales": {locale: {name, subtitle, keywords, …}}} for the live listing
        ("live"), the one being prepared ("prepared"), or the prepared one if any, else the live one."""
        versions = self.get(f"v1/apps/{app_id}/appStoreVersions", {
            "filter[platform]": "IOS", "limit": 200,
            "fields[appStoreVersions]": "versionString,appStoreState,appVersionState"})["data"]
        infos = self.get(f"v1/apps/{app_id}/appInfos", {"fields[appInfos]": "appStoreState,state"})["data"]
        wanted = {"live": (LIVE,), "prepared": (EDITABLE,), "newest": (EDITABLE, LIVE)}[which]
        for states in wanted:
            version = next((v for v in versions if state_of(v) in states), None)
            info = next((i for i in infos if state_of(i) in states), None)
            if version and info:
                break
        else:
            raise RuntimeError(f"App {app_id} has no {which} version on App Store Connect")
        attributes = lambda items, fields: {locale: {f: item["attributes"].get(f) for f in fields} for locale, item in items.items()}
        names = attributes(localizations(self, f"v1/appInfos/{info['id']}/appInfoLocalizations", "appInfoLocalizations",
                                              INFO_FIELDS), INFO_FIELDS)
        texts = attributes(localizations(self, f"v1/appStoreVersions/{version['id']}/appStoreVersionLocalizations",
                                              "appStoreVersionLocalizations", VERSION_FIELDS), VERSION_FIELDS)
        locales = {locale: {**names.get(locale, {}), **texts.get(locale, {})} for locale in sorted(set(names) | set(texts))}
        primary = self.get(f"v1/apps/{app_id}", {"fields[apps]": "primaryLocale"})["data"]["attributes"].get("primaryLocale")
        return {"version": version["attributes"]["versionString"], "state": state_of(version), "primaryLocale": primary,
                "locales": locales}
