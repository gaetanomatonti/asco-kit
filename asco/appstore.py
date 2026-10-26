"""Public App Store data from Apple's iTunes Search and Lookup APIs: no key, any app, any country.

A ranking here is the app's place in the iTunes Search API's results for a term. That API isn't the
App Store's own search: its order is close but not the same, and the App Store also personalizes. Read
a rank as a trend over days, not as the exact place a person sees.
"""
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
