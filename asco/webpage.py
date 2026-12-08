"""What the App Store's web page says about an app that the iTunes Lookup API doesn't: the subtitle, in-app
purchases with their prices, and the apps Apple shows as similar.

apps.apple.com isn't an API: the page carries its data as JSON in a script tag, in a shape Apple doesn't
document and changes when it likes. Everything here is read defensively, and a page that no longer has the
shape gives an error rather than a guess. No key, no cookie: the page anyone sees.
"""
import json
import re

from . import http

HOST = "apps.apple.com"
SOURCE = "apps.apple.com product page (undocumented)"
DATA = re.compile(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', re.S)


def address(app_id, country, url=None):
    """The page's address: the one Lookup gave (it doesn't redirect) when it's Apple's, else the short one."""
    if url and url.startswith(f"https://{HOST}/"):
        return url.split("?")[0]
    return f"https://{HOST}/{country.lower()}/app/id{int(app_id)}"


def parse(html):
    """{"subtitle", "inAppPurchases", "purchases": [{"name", "price"}], "similar": [{"id", "name", "subtitle"}]}
    from a product page's HTML. Raises when the page has no data of the known shape."""
    found = DATA.search(html)
    if not found:
        raise RuntimeError("the page has no data script")
    try:
        product = json.loads(found.group(1))["data"][0]["data"]
        lockup, shelves = product["lockup"], product.get("shelfMapping") or {}
    except (ValueError, LookupError, TypeError) as error:
        raise RuntimeError(f"the page's data has another shape: {error!r}")
    offer = lockup.get("offerDisplayProperties") or product.get("titleOfferDisplayProperties") or {}
    # The purchases are the only information row made of name and price pairs; its title is in the store's language.
    purchases = []
    for row in (shelves.get("information") or {}).get("items") or []:
        pairs = [item for item in row.get("items") or [] if item.get("$kind") == "textPair"]
        if pairs and all(re.search(r"\d", item.get("trailingText") or "") for item in pairs):
            purchases = [{"name": item.get("leadingText"), "price": item.get("trailingText")} for item in pairs]
            break
    similar = [{"id": int(item["adamId"]), "name": item.get("title"), "subtitle": item.get("subtitle")}
               for item in (shelves.get("similarItems") or {}).get("items") or []
               if str(item.get("adamId") or "").isdigit()]
    return {"subtitle": lockup.get("subtitle"), "inAppPurchases": bool(offer.get("hasInAppPurchases") or purchases),
            "purchases": purchases, "similar": similar}


def read(app_id, country, url=None, opener=None):
    """The page's extra data, with where it comes from. The address is Apple's own host or nothing is asked."""
    target = address(app_id, country, url)
    response = http.call(opener or http.default_opener(), "GET", target, headers={"User-Agent": "asco-kit"}, raw=True)
    if response.status != 200:
        raise RuntimeError(f"GET {target}: {response.status}")
    return {**parse(response.body.decode("utf-8", errors="replace")), "source": SOURCE}
