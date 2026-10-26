import base64
import datetime as dt
import json
import os
import subprocess
import unittest

from asco import ads
from support import Answer, Home, Opener, fixture, form

TOKEN = {"access_token": "token-1", "token_type": "Bearer", "expires_in": 3600, "scope": "searchadsorg"}


def unb64(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class Dates(unittest.TestCase):
    def test_last_week_is_the_last_published_sunday_to_saturday(self):
        noon = lambda day: dt.datetime(2026, 10, day, 12, tzinfo=dt.timezone.utc)
        # Thursday: last week, published on Monday.
        self.assertEqual(ads.last_week(now=noon(22)), (dt.date(2026, 10, 11), dt.date(2026, 10, 17)))
        # Saturday: the week isn't over, so the one before.
        self.assertEqual(ads.last_week(now=noon(24)), (dt.date(2026, 10, 11), dt.date(2026, 10, 17)))
        # Sunday, and Monday before 07:00 UTC: last week isn't published yet.
        self.assertEqual(ads.last_week(now=noon(18)), (dt.date(2026, 10, 4), dt.date(2026, 10, 10)))
        early_monday = dt.datetime(2026, 10, 19, 6, tzinfo=dt.timezone.utc)
        self.assertEqual(ads.last_week(now=early_monday), (dt.date(2026, 10, 4), dt.date(2026, 10, 10)))
        self.assertEqual(ads.last_week(now=noon(19)), (dt.date(2026, 10, 11), dt.date(2026, 10, 17)))

    def test_last_month_is_published_on_the_fifth(self):
        self.assertEqual(ads.last_month(dt.date(2026, 10, 22)), (dt.date(2026, 9, 1), dt.date(2026, 9, 30)))
        self.assertEqual(ads.last_month(dt.date(2026, 10, 4)), (dt.date(2026, 8, 1), dt.date(2026, 8, 31)))
        self.assertEqual(ads.last_month(dt.date(2026, 1, 3)), (dt.date(2025, 11, 1), dt.date(2025, 11, 30)))


class Client(Home):
    def client(self, answer, clock=lambda: 1_800_000_000):
        self.slept = []
        self.opener = Opener(answer)
        return ads.Ads(self.ads_account(), opener=self.opener, sleep=self.slept.append, clock=clock)

    @staticmethod
    def answers(*replies):
        """Token requests always get a token; the API requests get `replies` in order."""
        queue = list(replies)
        return lambda request: Answer(200, TOKEN) if "appleid.apple.com" in request["url"] else queue.pop(0)

    def test_signs_in_with_a_client_secret_apple_can_verify(self):
        client = self.client(self.answers(Answer(200, {"result": []})))
        client.request("GET", "acls")
        token_request = self.opener.requests[0]
        self.assertEqual(token_request["url"], ads.TOKEN)
        fields = form(token_request)
        self.assertEqual((fields["grant_type"], fields["client_id"], fields["scope"]),
                         ("client_credentials", "SEARCHADS.client", "searchadsorg"))
        header, claims, signature = fields["client_secret"].split(".")
        self.assertEqual(json.loads(unb64(header)), {"alg": "ES256", "kid": "kid"})
        self.assertEqual(json.loads(unb64(claims)), {"sub": "SEARCHADS.client", "iss": "SEARCHADS.team",
                                                     "aud": "https://appleid.apple.com", "iat": 1_800_000_000,
                                                     "exp": 1_800_003_600})
        # The signature verifies against the key's public half, as Apple's server would check it.
        raw = unb64(signature)
        der_int = lambda b: (lambda v: b"\x02" + bytes([len(v)]) + v)(b"\0" + b.lstrip(b"\0") if b.lstrip(b"\0")[0] & 0x80 else b.lstrip(b"\0"))
        body = der_int(raw[:32]) + der_int(raw[32:])
        der = b"\x30" + bytes([len(body)]) + body
        public = os.path.join(self.home, "public.pem")
        subprocess.run(["openssl", "ec", "-in", self.key, "-pubout", "-out", public], check=True, capture_output=True)
        signature_file = os.path.join(self.home, "sig.der")
        with open(signature_file, "wb") as file:
            file.write(der)
        verified = subprocess.run(["openssl", "dgst", "-sha256", "-verify", public, "-signature", signature_file],
                                  input=f"{header}.{claims}".encode(), capture_output=True)
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
        api_request = self.opener.requests[1]
        self.assertEqual(api_request["headers"]["Authorization"], "Bearer token-1")
        self.assertEqual(api_request["headers"]["X-ap-context"], "adAccountId=1234567")

    def test_keeps_the_token_in_memory_until_a_minute_before_it_expires(self):
        now = [1_800_000_000]
        client = self.client(self.answers(Answer(200, {}), Answer(200, {}), Answer(200, {})), clock=lambda: now[0])
        client.request("GET", "acls")
        now[0] += 3500
        client.request("GET", "acls")
        now[0] += 50
        client.request("GET", "acls")
        self.assertEqual([r["url"] == ads.TOKEN for r in self.opener.requests], [True, False, False, True, False])
        self.assertEqual(os.listdir(self.home), ["key.pem"])  # nothing written beside the test's own key

    def test_popularity_asks_for_the_last_week_and_reads_apple_rows(self):
        client = self.client(self.answers(Answer(200, fixture("ads-popularity.json"))))
        rows = client.popularity(["it", "US"], terms=["Cucina", "sourdough", "recipes"])
        self.assertEqual([(r["searchTerm"], r["countryOrRegion"], r["searchPopularity1to100"]) for r in rows],
                         [("recipes", "US", 60), ("cucina", "IT", 52)])
        body = self.opener.json_bodies()[0]
        start, end = ads.last_week()
        self.assertEqual(body["timeRange"], {"start": start.isoformat(), "end": end.isoformat(),
                                             "granularity": "WEEKLY_SUN_SAT", "timeZone": "UTC"})
        self.assertEqual(body["filters"], [
            {"field": "countryOrRegion", "operator": "IN", "value": ["IT", "US"]},
            {"field": "searchTerm", "operator": "IN", "value": ["cucina", "sourdough", "recipes"]}])
        self.assertEqual(self.opener.requests[1]["url"], ads.API + "insights/apps/search-term-popularity/query")

    def test_follows_pages_until_the_total(self):
        row = {"searchTerm": "x", "countryOrRegion": "IT"}
        ads.PAGE, previous = 2, ads.PAGE
        self.addCleanup(setattr, ads, "PAGE", previous)
        client = self.client(self.answers(
            Answer(200, {"result": {"rows": [row, row]}, "pagination": {"totalCount": 3}}),
            Answer(200, {"result": {"rows": [row]}, "pagination": {"totalCount": 3}})))
        self.assertEqual(len(client.popularity(["IT"], top=3)), 3)
        self.assertEqual([b["pagination"]["offset"] for b in self.opener.json_bodies()], [0, 2])

    def test_waits_out_rate_limits(self):
        client = self.client(self.answers(Answer(429, {}, {"Retry-After": "3"}), Answer(429, {}),
                                          Answer(200, {"ok": True}, {"RateLimit-Remaining": "0", "RateLimit-Reset": "5"})))
        self.assertEqual(client.request("GET", "acls"), {"ok": True})
        self.assertEqual(self.slept, [3.0, 4.0, 5.0])

    def test_signs_in_again_once_on_401(self):
        client = self.client(self.answers(Answer(401, {}), Answer(200, {"ok": True})))
        self.assertEqual(client.request("GET", "acls"), {"ok": True})
        self.assertEqual(sum(r["url"] == ads.TOKEN for r in self.opener.requests), 2)

    def test_refuses_anything_but_reads(self):
        client = self.client(self.answers())
        for method, path in (("POST", "campaigns"), ("PUT", "campaigns/1"), ("DELETE", "keywords/1"),
                             ("POST", "keywords/bulk-create")):
            with self.assertRaises(ads.WriteRefused):
                client.request(method, path, {})
        self.assertEqual(self.opener.requests, [])

    def test_reports_apple_errors(self):
        client = self.client(self.answers(Answer(400, {"error": {"errors": [
            {"messageCode": "INVALID_INPUT", "message": "granularity is required", "field": "timeRange"}]}})))
        with self.assertRaisesRegex(RuntimeError, "400 INVALID_INPUT granularity is required timeRange"):
            client.popularity(["IT"], terms=["x"])


if __name__ == "__main__":
    unittest.main()
