"""Public App Store data from Apple's iTunes Search and Lookup APIs: no key, any app, any country.

A ranking here is the app's place in the iTunes Search API's results for a term. That API isn't the
App Store's own search: its order is close but not the same, and the App Store also personalizes. Read
a rank as a trend over days, not as the exact place a person sees.
"""
import re
import time

from . import http

SEARCH = "https://itunes.apple.com/search"
LOOKUP = "https://itunes.apple.com/lookup"
# The most the Search API returns; an app past it is "not in the first 200".
DEPTH = 200
FIELDS = ("trackId", "trackName", "bundleId", "sellerName", "primaryGenreName", "averageUserRating", "userRatingCount",
          "version", "currentVersionReleaseDate", "releaseDate", "price", "trackViewUrl")


def summary(result):
    return {field: result.get(field) for field in FIELDS}


# The last part of an App Store image's address is its size, e.g. ".../392x696bb.jpg".
SIZED = re.compile(r"/\d+x\d+[a-z]*\.(?:jpg|jpeg|png|webp)$")


def sized(url):
    """The image's address with its size left open: put "1290x2796" for "{w}x{h}" and Apple scales the image
    to fit inside it, keeping its shape and never past the size it was uploaded at. None when the address
    isn't shaped like one of Apple's."""
    if not url or not SIZED.search(url):
        return None
    return SIZED.sub("/{w}x{h}bb.png", url)


def images(urls):
    """Images in the order the App Store shows them."""
    return [{"position": index + 1, "url": url, "sized": sized(url)} for index, url in enumerate(urls or [])]


def page(result):
    """What an app's product page shows in one country, from a Lookup result: texts, icon, screenshots per
    device in their order. The subtitle and in-app purchases aren't in this API (asco/webpage.py reads them)."""
    return {"id": result.get("trackId"), "name": result.get("trackName"), "bundleId": result.get("bundleId"),
            "seller": result.get("sellerName"), "sellerId": result.get("artistId"),
            "url": result.get("trackViewUrl"),
            "genre": result.get("primaryGenreName"), "genres": result.get("genres") or [],
            "price": result.get("price"), "formattedPrice": result.get("formattedPrice"),
            "currency": result.get("currency"),
            "ratings": result.get("userRatingCount"), "average": result.get("averageUserRating"),
            "version": result.get("version"), "updated": result.get("currentVersionReleaseDate"),
            "released": result.get("releaseDate"), "minimumOs": result.get("minimumOsVersion"),
            "contentRating": result.get("contentAdvisoryRating"), "bytes": result.get("fileSizeBytes"),
            "languages": result.get("languageCodesISO2A") or [],
            "description": result.get("description"), "releaseNotes": result.get("releaseNotes"),
            "icon": {"url": result.get("artworkUrl512"), "sized": sized(result.get("artworkUrl512"))},
            "screenshots": {"iphone": images(result.get("screenshotUrls")),
                            "ipad": images(result.get("ipadScreenshotUrls"))}}


class Store:
    def __init__(self, opener=None, sleep=time.sleep):
        self.opener = opener or http.default_opener()
        self.sleep = sleep

    def get(self, url, params):
        # The Search API allows about 20 calls a minute and answers 403 or 429 past it; a 5xx is
        # usually gone on the next try.
        for wait in (30, 60, 0):
            response = http.call(self.opener, "GET", url, params)
            if response.status not in (403, 429) and response.status < 500 or not wait:
                break
            self.sleep(wait)
        if response.status != 200:
            raise RuntimeError(f"GET {url}: {response.status} {response.body}")
        return response.body.get("results", [])

    def search(self, term, country, limit=DEPTH):
        return self.get(SEARCH, {"term": term, "country": country.lower(), "entity": "software",
                                 "limit": min(limit, DEPTH)})

    def lookup(self, app_ids, country):
        ids = ",".join(str(app_id) for app_id in app_ids)
        return self.get(LOOKUP, {"id": ids, "country": country.lower(), "entity": "software"})

    def rank(self, app_id, term, country, results=None):
        """{"rank": 1-based place or None past the results, "of": how many came back, "top": the first
        three}. `results` reuses a search already made for the term."""
        results = self.search(term, country) if results is None else results
        rank = next((index + 1 for index, result in enumerate(results) if result.get("trackId") == int(app_id)), None)
        return {"term": term, "country": country.upper(), "rank": rank, "of": len(results),
                "top": [result.get("trackName") for result in results[:3]]}
