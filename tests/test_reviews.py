"""asco/reviews.py and `asco reviews` without the network: App Store Connect's customerReviews and the App
Store's public feed shaped like their answers on 2026-10-23."""
import json
import unittest
import urllib.parse
from unittest import mock

from asco import appstore, asc, history, reviews
from support import Answer, Home, Opener, run

ACME, BRAMBLE = 9876543210, 1000000001


def feed_entry(review_id, rating, title, body, day="2026-10-18", version="1.0.40"):
    return {"author": {"name": {"label": "a nickname"}}, "id": {"label": review_id}, "im:rating": {"label": str(rating)},
            "title": {"label": title}, "content": {"label": body}, "im:version": {"label": version},
            "updated": {"label": f"{day}T16:00:42-07:00"}}


class Parsing(unittest.TestCase):
    def test_public_feed_keeps_words_and_rating_never_names(self):
        opener = Opener(lambda request: Answer(200, {"feed": {"entry": [
            {"im:name": {"label": "the app itself"}},  # older feeds open with the app: skipped
            feed_entry("1", 5, "Just love", "warm colours"), feed_entry("2", 3, "Savory", "needs fixes", day="2026-09-29")]}}))
        rows = reviews.public(BRAMBLE, "us", opener=opener)
        self.assertEqual([(r["id"], r["day"], r["country"], r["rating"], r["title"]) for r in rows],
                         [("rss:1", "2026-10-18", "US", 5, "Just love"), ("rss:2", "2026-09-29", "US", 3, "Savory")])
        self.assertNotIn("a nickname", json.dumps(rows))
        self.assertIn("/us/rss/customerreviews/page=1/id=1000000001/sortBy=mostRecent/json", opener.requests[0]["url"])

    def test_one_entry_feed_and_no_reviews(self):
        single = Opener(lambda request: Answer(200, {"feed": {"entry": feed_entry("9", 4, "One", "only one")}}))
        self.assertEqual(len(reviews.public(BRAMBLE, "it", opener=single)), 1)
        empty = Opener(lambda request: Answer(200, {"feed": {"author": {}}}))
        self.assertEqual(reviews.public(BRAMBLE, "it", opener=empty), [])

    def test_own_reviews_from_app_store_connect_with_two_letter_countries(self):
        class Client:
            calls = []

            def get(self, path, params=None):
                self.calls.append(path)
                if path.startswith("https://"):
                    return {"data": [{"id": "r2", "attributes": {"rating": 4, "title": "Bello", "body": "crema",
                                                                 "createdDate": "2026-10-24T09:00:00-07:00", "territory": "CHE"}}]}
                return {"data": [{"id": "r1", "attributes": {"rating": 5, "title": "Love", "body": "bake",
                                                             "createdDate": "2026-10-24T10:00:00-07:00", "territory": "ITA"}}],
                        "links": {"next": "https://api.appstoreconnect.apple.com/v1/apps/1/customerReviews?cursor=x"}}
        rows = reviews.own(Client(), ACME)
        self.assertEqual([(r["id"], r["country"], r["rating"], r["day"]) for r in rows],
                         [("asc:r1", "IT", 5, "2026-10-24"), ("asc:r2", "CH", 4, "2026-10-24")])


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT", "US"]\n'
                                f'competitors = [{BRAMBLE}]\n')
        self.write("accounts.toml", f'[team.developer]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n')

        def store(request):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request["url"]).query))
            if "/rss/" in request["url"]:
                country = request["url"].split("/")[3].upper()
                return Answer(200, {"feed": {"entry": [feed_entry(f"{country}-1", 5, "Love", "toppings")]
                                             if country == "US" else []}})
            count = {ACME: 0, BRAMBLE: 8 if query["country"] == "us" else 0}
            return Answer(200, {"results": [{"trackId": i, "trackName": f"app {i}", "userRatingCount": count[i],
                                             "averageUserRating": 4.62 if count[i] else 0} for i in (ACME, BRAMBLE)]})
        self.opener = Opener(store)
        init = appstore.Store.__init__
        self.enterContext(mock.patch.object(appstore.Store, "__init__", lambda s, opener=None, **kw: init(s, self.opener)))
        self.enterContext(mock.patch("asco.http.default_opener", lambda: self.opener))
        self.enterContext(mock.patch.object(asc.Connect, "get", lambda s, path, params=None: {"data": [
            {"id": "r1", "attributes": {"rating": 5, "title": "Bellissima", "body": "il pasta", "createdDate": "2026-10-23T10:00:00Z",
                                        "territory": "ITA"}}]}))

    def test_ratings_and_reviews_into_the_history_once(self):
        code, out, err = run("reviews", "acme", "--days", "10000", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["read"]["new"], 2)  # Acme's own, and Bramble's in the US
        self.assertIn({"country": "US", "app": "acme", "ratings": 0, "average": 0, "day": data["ratings"][0]["day"]}, data["ratings"])
        self.assertEqual({(r["app"], r["country"], r["rating"]) for r in data["reviews"]},
                         {("acme", "IT", 5), (str(BRAMBLE), "US", 5)})
        code, out, _ = run("reviews", "acme", "--days", "10000", "--json")
        self.assertEqual(json.loads(out)["read"]["new"], 0)

    def test_unanswered_lists_the_apps_own_reviews_with_ids(self):
        code, out, err = run("reviews", "acme", "--days", "10000", "--unanswered")
        self.assertEqual(code, 0, err)
        self.assertIn("[asc:r1]", out)
        self.assertNotIn(str(BRAMBLE), out.split("\n\n", 1)[1])
        database = history.connect()
        history.save_response(database, "asc:r1", "2026-10-24", "PUBLISHED")
        database.commit()
        code, out, _ = run("reviews", "acme", "--days", "10000", "--unanswered", "--offline")
        self.assertIn("No unanswered reviews", out)

    def test_track_records_ratings_from_its_listing_lookup(self):
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["US"]\ncompetitors = [{BRAMBLE}]\n')
        code, _, err = run("track", "acme", "--no-popularity")
        self.assertEqual(code, 0, err)
        rows = history.ratings_history(history.connect(), [BRAMBLE])
        self.assertEqual([(r["country"], r["count"], r["average"]) for r in rows], [("US", 8, 4.62)])


class Answers(Home):
    def client(self, answer=lambda request: Answer(201, {"data": {"attributes": {"state": "PENDING_PUBLISH"}}})):
        self.opener = Opener(answer)
        return asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": self.key}, self.opener,
                           allow=asc.REVIEW_RESPONSES)

    def test_own_reviews_carry_their_answer(self):
        class Client:
            def get(self, path, params=None):
                return {"data": [
                    {"id": "r1", "attributes": {"rating": 2, "title": "Crash", "body": "", "createdDate": "2026-10-24T10:00:00Z",
                                                "territory": "ITA"},
                     "relationships": {"response": {"data": {"type": "customerReviewResponses", "id": "a1"}}}},
                    {"id": "r2", "attributes": {"rating": 1, "title": "No", "body": "", "createdDate": "2026-10-24T11:00:00Z",
                                                "territory": "ITA"}, "relationships": {"response": {"data": None}}}],
                    "included": [{"type": "customerReviewResponses", "id": "a1", "attributes": {
                        "responseBody": "Fixed in 1.1", "lastModifiedDate": "2026-10-25T08:00:00Z", "state": "PUBLISHED"}}]}
        rows = reviews.own(Client(), ACME)
        self.assertEqual(rows[0]["response"], {"day": "2026-10-25", "state": "PUBLISHED", "body": "Fixed in 1.1"})
        self.assertIsNone(rows[1]["response"])
        database = history.connect()
        history.save_reviews(database, ACME, rows)
        self.assertEqual({r["review_id"]: r["answered"] for r in history.reviews_list(database, [ACME])},
                         {"asc:r1": "PUBLISHED", "asc:r2": None})

    def test_a_dry_run_sends_nothing(self):
        client = self.client()
        self.assertEqual(reviews.reply(client, "asc:r1", "  Grazie!  "),
                         {"review": "asc:r1", "text": "Grazie!", "sent": False, "state": ""})
        self.assertEqual(self.opener.requests, [])

    def test_sends_one_answer_linked_to_the_review(self):
        client = self.client()
        result = reviews.reply(client, "asc:r1", "Grazie!", apply=True)
        self.assertEqual((result["sent"], result["state"]), (True, "PENDING_PUBLISH"))
        request = self.opener.requests[0]
        self.assertEqual((request["method"], request["url"]),
                         ("POST", "https://api.appstoreconnect.apple.com/v1/customerReviewResponses"))
        self.assertEqual(json.loads(request["body"])["data"]["relationships"]["review"]["data"],
                         {"type": "customerReviews", "id": "r1"})

    def test_refuses_what_cant_be_an_answer(self):
        client = self.client()
        for review, text in (("asc:r1", " "), ("asc:r1", "x" * (reviews.MAX_ANSWER + 1)), ("rss:9", "Grazie")):
            with self.assertRaises(RuntimeError):
                reviews.reply(client, review, text, apply=True)
        self.assertEqual(self.opener.requests, [])

    def test_the_answering_client_cant_touch_the_listing(self):
        client = self.client()
        with self.assertRaises(asc.WriteRefused):
            client.call("PATCH", "v1/appStoreVersionLocalizations/x", body={})
        with self.assertRaises(asc.WriteRefused):
            client.call("DELETE", "v1/customerReviewResponses/a1")


if __name__ == "__main__":
    unittest.main()
