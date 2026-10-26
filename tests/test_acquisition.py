"""Downloads and where people came from (asco/analytics.py's acquisition reports, history.acquisition), and the
report counting each pre-order once. Shaped like Acme's launch: 7 pre-orders on 20–21 October 2026, released
on the 22nd (Pacific time), where Apple's downloads report marks the 7 fulfilled pre-orders "Pre-order"."""
import unittest

from asco import analytics, cli, history, report
from support import Home

ACME = 9876543210


def raw(day, kind, counts, source="App referrer", preorder=False, info="", campaign="", event=None):
    return {"Date": day, "App Apple Identifier": str(ACME), "Download Type": kind, "Event": event or "",
            "Pre-Order": "Pre-order" if preorder else "", "Source Type": source, "Source Info": info,
            "Campaign": campaign, "Page Type": "Product page", "Device": "iPhone", "Territory": "IT", "Counts": str(counts)}


class Rows(unittest.TestCase):
    def test_download_rows_keep_the_pre_order_mark_and_skip_other_apps(self):
        rows = analytics.acquisition_rows(ACME, [raw("2026-10-22", "First-time download", 4, preorder=True),
                                                    {**raw("2026-10-22", "First-time download", 9), "App Apple Identifier": "1"}])
        self.assertEqual([(r["event"], r["preorder"], r["counts"]) for r in rows], [("First-time download", True, 4)])


class Stored(Home):
    def save(self, database, instance, day, report, rows):
        history.save_acquisition(database, ACME, {"id": instance, "day": day}, "ONGOING", report,
                                 analytics.acquisition_rows(ACME, rows))

    def test_each_day_from_its_latest_instance_new_apart_from_fulfilled_pre_orders(self):
        database = history.connect()
        # The instance of the 23rd and the one of the 24th both carry the 22nd: summed, the launch doubled.
        first = [raw("2026-10-22", "First-time download", 1), raw("2026-10-22", "First-time download", 4, preorder=True)]
        second = first + [raw("2026-10-22", "First-time download", 3, source="App Store search", preorder=True),
                          raw("2026-10-23", "First-time download", 7), raw("2026-10-23", "Restore", 1)]
        self.save(database, "i-23", "2026-10-23", "downloads", first)
        self.save(database, "i-24", "2026-10-24", "downloads", second)
        days = {r["day"]: r for r in history.acquisition(database, ACME, "downloads")}
        self.assertEqual((days["2026-10-22"]["new"], days["2026-10-22"]["preorders"]), (1, 7))
        self.assertEqual((days["2026-10-23"]["new"], days["2026-10-23"]["restores"]), (7, 1))
        by_source = history.acquisition(database, ACME, "downloads", by="source")
        self.assertIn({"day": "2026-10-22", "source": "App Store search", "new": 0, "preorders": 3, "redownloads": 0,
                       "restores": 0}, by_source)

    def test_campaigns_and_referrers_from_the_detailed_reports(self):
        database = history.connect()
        self.save(database, "e-24", "2026-10-24", "engagement_detailed",
                  [raw("2026-10-23", "", 9, info="com.burbn.instagram", campaign="instagram", event="Page view")])
        self.save(database, "d-24", "2026-10-24", "downloads_detailed",
                  [raw("2026-10-23", "First-time download", 5, info="com.burbn.instagram", campaign="instagram")])
        rows = cli.analytics_rows(database, ACME, None, "campaign")
        self.assertEqual([(r["campaign"], r["page_views"], r["downloads"]) for r in rows], [("instagram", 9, 5)])
        rows = cli.analytics_rows(database, ACME, None, "referrer")
        self.assertEqual(rows[0]["referrer"], "com.burbn.instagram")


def sale(day, kind, units, country="IT", cancelled=0):
    return {"day": day, "kind": kind, "country": country, "units": units, "cancelled": cancelled}


class Report(unittest.TestCase):
    # 3 pre-orders in Italy, 2 in the UK; at the release on the 23rd they're downloads, plus 10 new in Italy.
    SALES = [sale("2026-10-20", "preorder", 3), sale("2026-10-21", "preorder", 2, "GB"),
             sale("2026-10-23", "download", 13), sale("2026-10-23", "download", 2, "GB")]

    def test_a_pre_order_counts_once_when_it_becomes_a_download(self):
        self.assertEqual(report.acquired(self.SALES, ("2026-10-17", "2026-10-23")), 15)
        self.assertEqual(report.acquired(self.SALES, ("2026-10-17", "2026-10-23"), "country"), {"IT": 13, "GB": 2})
        # Before the release only the pre-orders; the week of the release only the new downloads.
        self.assertEqual(report.acquired(self.SALES, ("2026-10-14", "2026-10-21")), 5)
        self.assertEqual(report.acquired(self.SALES, ("2026-10-22", "2026-10-28")), 10)

    def test_a_cancelled_pre_order_never_became_a_download(self):
        sales = [sale("2026-10-20", "preorder", 3, cancelled=1), sale("2026-10-23", "download", 2)]
        self.assertEqual(report.acquired(sales, ("2026-10-17", "2026-10-23")), 2)

    def test_downloads_per_source_and_campaigns_in_the_report(self):
        engagement = [{"day": "2026-10-23", "source": "App referrer", "impressions": 0, "page_views": 25, "get_taps": 0}]
        downloads = [{"day": "2026-10-23", "source": "App referrer", "new": 7, "preorders": 0, "restores": 1}]
        campaigns = [{"day": "2026-10-23", "campaign": "instagram", "page_views": 9, "downloads": 0}]
        result = report.build(7, by_source=engagement, by_country=[], sales=self.SALES, ranks=[], popularity=[],
                              ratings=[], reviews=[], downloads=downloads, campaigns=campaigns)
        self.assertEqual(result["sources"][0]["downloads"], 7)
        self.assertEqual(result["campaigns"], [{"campaign": "instagram", "page_views": 9, "downloads": 0}])
        self.assertEqual(result["funnel"]["now"]["acquired"], 15)


if __name__ == "__main__":
    unittest.main()
