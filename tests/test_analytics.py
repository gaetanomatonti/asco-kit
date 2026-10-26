"""asco/analytics.py and `asco analytics` / `asco reports` without the network: answers shaped like App Store
Connect's for Acme on 2026-10-22 (two requests, one engagement report, instances that restate days)."""
import gzip
import json
import unittest
from unittest import mock

from asco import analytics, asc, history
from support import Answer, Home, Opener, run

ACME = 9876543210
HEADER = ["Date", "App Name", "App Apple Identifier", "Event", "Page Type", "Source Type", "Engagement Type",
          "Device", "Platform Version", "Territory", "Counts", "Unique Counts"]


def segment(rows):
    lines = ["\t".join(HEADER)] + ["\t".join(str(r.get(h, "")) for h in HEADER) for r in rows]
    return gzip.compress("\n".join(lines).encode())


def event(day, kind, counts, territory="IT", source="App Store search", engagement="", app=ACME):
    return {"Date": day, "App Name": "Acme", "App Apple Identifier": app, "Event": kind, "Page Type": "No page",
            "Source Type": source, "Engagement Type": engagement, "Device": "iPhone", "Territory": territory,
            "Counts": counts, "Unique Counts": counts}


class StandIn:
    """App Store Connect's Analytics endpoints, and the segment files at their own URLs."""

    def __init__(self, requests=(("ongoing", "ONGOING", False), ("snapshot", "ONE_TIME_SNAPSHOT", False))):
        self.requests = list(requests)
        self.posts = []
        # Oct 20 restated by every instance (the bug of 2026-10-22: summed, it counted three times).
        self.segments = {
            "s-snap": segment([event("2026-10-19", "Impression", 4), event("2026-10-20", "Impression", 70)]),
            "s-1": segment([event("2026-10-19", "Impression", 4), event("2026-10-20", "Impression", 78),
                            event("2026-10-20", "Tap", 7, engagement="Get")]),
            "s-2": segment([event("2026-10-20", "Impression", 78), event("2026-10-20", "Tap", 7, engagement="Get"),
                            event("2026-10-20", "Page view", 24, territory="GB"),
                            event("2026-10-21", "Impression", 48), event("2026-10-21", "Impression", 5, app=1)]),
        }
        self.instances = {"report-ongoing": [("i-1", "2026-10-21", "s-1"), ("i-2", "2026-10-22", "s-2")],
                          "report-snapshot": [("i-snap", "2026-10-20", "s-snap")]}

    def get(self, path, params=None):
        if path.endswith("/analyticsReportRequests"):
            return {"data": [{"id": i, "attributes": {"accessType": a, "stoppedDueToInactivity": s}}
                             for i, a, s in self.requests]}
        if path.endswith("/reports"):
            kind = path.split("/")[2]
            return {"data": [{"id": f"report-{kind}-detailed", "attributes": {"name": "App Store Discovery and Engagement Detailed"}},
                             {"id": f"report-{kind}", "attributes": {"name": "App Store Discovery and Engagement Standard"}},
                             {"id": "other", "attributes": {"name": "App Store Installation and Deletion Standard"}}]}
        if path.endswith("/instances"):
            report = path.split("/")[2]
            return {"data": [{"id": i, "attributes": {"processingDate": d}} for i, d, _ in self.instances.get(report, [])]}
        if path.endswith("/segments"):
            instance = path.split("/")[2]
            name = next(s for reports in self.instances.values() for i, _, s in reports if i == instance)
            return {"data": [{"id": name, "attributes": {"url": f"https://example-bucket.s3.amazonaws.com/{name}?sig=x"}}]}
        raise AssertionError(path)

    def call(self, method, path, params=None, body=None):
        self.posts.append(body)
        return 201, {"data": {"id": "new"}}


class Requests(unittest.TestCase):
    def test_creates_only_what_is_missing(self):
        stand_in = StandIn(requests=[("old", "ONGOING", True), ("snap", "ONE_TIME_SNAPSHOT", False)])
        self.assertEqual(analytics.request(stand_in, ACME), [("ONGOING", "created"), ("ONE_TIME_SNAPSHOT", "already there")])
        self.assertEqual(stand_in.posts, [{"data": {"type": "analyticsReportRequests", "attributes": {"accessType": "ONGOING"},
                                                    "relationships": {"app": {"data": {"type": "apps", "id": str(ACME)}}}}}])

    def test_an_admin_key_may_only_create_report_requests(self):
        home = Home("setUp")
        home.setUp()
        self.addCleanup(home.doCleanups)
        opener = Opener(lambda request: Answer(201, {"data": {}}))
        client = asc.Connect({"key_id": "k", "issuer_id": "i", "private_key": home.key}, opener, allow=asc.ANALYTICS_REQUESTS)
        self.assertEqual(client.call("POST", "v1/analyticsReportRequests", body={})[0], 201)
        for method, path in (("POST", "v1/users"), ("DELETE", "v1/analyticsReportRequests/x"),
                             ("PATCH", "v1/appStoreVersionLocalizations/x"), ("POST", "v1/analyticsReportRequests/x")):
            with self.assertRaises(asc.WriteRefused):
                client.call(method, path, body={})
        self.assertEqual(len(opener.requests), 1)

    def test_segments_only_over_https(self):
        with self.assertRaisesRegex(RuntimeError, "isn't https"):
            analytics.download("http://example.com/x")


class Reading(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.sales_and_reports]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n'
                                    'vendor_number = "12345678"\n')
        self.stand_in = StandIn()
        self.enterContext(mock.patch.object(asc.Connect, "get", lambda s, path, params=None: self.stand_in.get(path, params)))
        self.enterContext(mock.patch.object(analytics, "download", lambda url, opener=None:
                                            self.parse(url)))

    def parse(self, url):
        name = url.split("/")[-1].split("?")[0]
        text = gzip.decompress(self.stand_in.segments[name]).decode()
        lines = text.splitlines()
        return [dict(zip(lines[0].split("\t"), line.split("\t"))) for line in lines[1:]]

    def test_each_day_comes_from_the_latest_instance_that_has_it(self):
        code, out, err = run("analytics", "acme", "--days", "10000", "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["read"]["newInstances"], 3)
        self.assertEqual([(r["day"], r["impressions"], r["page_views"], r["get_taps"]) for r in data["rows"]],
                         [("2026-10-19", 4, 0, 0), ("2026-10-20", 78, 24, 7), ("2026-10-21", 48, 0, 0)])
        # Read again: nothing new is downloaded, nothing changes.
        code, out, _ = run("analytics", "acme", "--days", "10000", "--json")
        self.assertEqual(json.loads(out)["read"]["newInstances"], 0)
        self.assertEqual(json.loads(out)["rows"], data["rows"])

    def test_split_by_territory(self):
        run("analytics", "acme")
        rows = history.engagement(history.connect(), ACME, by="territory")
        self.assertIn({"day": "2026-10-20", "territory": "GB", "impressions": 0, "page_views": 24, "get_taps": 0}, rows)

    def test_says_when_apple_has_no_report_yet_or_stopped_one(self):
        self.stand_in.instances = {}
        self.stand_in.requests = [("ongoing", "ONGOING", True)]
        self.stand_in.get = (lambda original: lambda path, params=None: (
            {"data": []} if path.endswith("/reports") else original(path, params)))(self.stand_in.get)
        code, out, _ = run("analytics", "acme")
        self.assertIn("Apple hasn't made the first report yet for: ONGOING", out)
        self.assertIn("Stopped by Apple for inactivity: ONGOING", out)


if __name__ == "__main__":
    unittest.main()
