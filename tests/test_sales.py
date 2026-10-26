"""asco/sales.py and `asco sales` without the network: reports shaped like Apple's real ones for Acme's
pre-order (read on 2026-10-22: PRE_ORDER SUMMARY 1_0, tab-separated, gzipped; 404 on a day with none)."""
import datetime as dt
import gzip
import json
import unittest
from unittest import mock

from asco import asc, history, sales
from support import Home, run

ACME = 9876543210
PREORDER_HEADER = ["Provider", "Provider Country", "SKU", "Developer", "Title", "Pre-Order Start Date",
                   "Pre-Order End Date", "Ordered", "Cancelled", "Cumulative Ordered", "Cumulative Cancelled",
                   "Start Date", "End Date", "Country Code", "Apple Identifier", "Device", "Supported Platforms",
                   "Category", "Client"]
SALES_HEADER = ["Provider", "Provider Country", "SKU", "Developer", "Title", "Version", "Product Type Identifier",
                "Units", "Developer Proceeds", "Begin Date", "End Date", "Customer Currency", "Country Code",
                "Currency of Proceeds", "Apple Identifier", "Customer Price", "Promo Code", "Parent Identifier",
                "Subscription", "Period", "Category", "CMB", "Device", "Supported Platforms", "Proceeds Reason",
                "Preserved Pricing", "Client", "Order Type"]


def tsv(header, rows):
    lines = ["\t".join(header)] + ["\t".join(str(row.get(h, "")) for h in header) for row in rows]
    return gzip.compress("\n".join(lines).encode())


def preorder(country, device, ordered, cancelled=0, app=ACME):
    return {"Title": "Acme - Digital Sourdough", "Ordered": ordered, "Cancelled": cancelled,
            "Country Code": country, "Apple Identifier": app, "Device": device,
            "Pre-Order Start Date": "10/19/2026", "Pre-Order End Date": "10/23/2026", "Client": "App Store"}


def sale(country, device, kind, units, app=ACME):
    return {"Title": "Acme", "Product Type Identifier": kind, "Units": units, "Country Code": country,
            "Apple Identifier": app, "Device": device}


class Reports:
    """Answers download() like App Store Connect: a gzipped report, or 404 for a day without one."""

    def __init__(self, days):
        self.days, self.calls = days, []

    def download(self, path, params):
        self.calls.append(params)
        kind = "preorder" if params["filter[reportType]"] == "PRE_ORDER" else "sales"
        rows = self.days.get((params["filter[reportDate]"], kind))
        if rows is None:
            return 404, {"errors": [{"detail": "There were no sales for the date specified."}]}
        return 200, tsv(PREORDER_HEADER if kind == "preorder" else SALES_HEADER, rows)


class Parsing(unittest.TestCase):
    def test_pre_orders_and_downloads_of_the_app_only(self):
        reports = Reports({
            ("2026-10-20", "preorder"): [preorder("IT", "iPhone", 3), preorder("GB", "iPhone", 2),
                                         preorder("US", "iPhone", 9, app=1)],
            ("2026-10-24", "sales"): [sale("IT", "iPhone", "1F", 5), sale("IT", "iPad", "1T", 1),
                                      sale("IT", "iPhone", "7F", 2), sale("IT", "iPhone", "IA1", 4)],
        })
        rows = sales.fetch(reports, "12345678", ACME, 5, today=dt.date(2026, 10, 25))
        self.assertEqual([(r["day"], r["kind"], r["country"], r["device"], r["units"]) for r in rows], [
            ("2026-10-24", "download", "IT", "iPhone", 5), ("2026-10-24", "download", "IT", "iPad", 1),
            ("2026-10-24", "update", "IT", "iPhone", 2), ("2026-10-20", "preorder", "IT", "iPhone", 3),
            ("2026-10-20", "preorder", "GB", "iPhone", 2)])
        # Every day asked twice (pre-orders, sales), never today (its reports don't exist yet).
        self.assertEqual(len(reports.calls), 10)
        self.assertNotIn("2026-10-25", {c["filter[reportDate]"] for c in reports.calls})
        self.assertEqual({(c["filter[reportType]"], c["filter[version]"]) for c in reports.calls},
                         {("PRE_ORDER", "1_0"), ("SALES", "1_1")})

    def test_other_errors_are_errors(self):
        class Forbidden:
            def download(self, path, params):
                return 403, {"errors": [{"detail": "The API key in use does not allow this request"}]}
        with self.assertRaisesRegex(RuntimeError, "403 The API key in use does not allow"):
            sales.fetch(Forbidden(), "1", ACME, 1)


class Command(Home):
    def setUp(self):
        super().setUp()
        self.write("apps.toml", f'[acme]\nid = {ACME}\naccount = "team"\ncountries = ["IT"]\n')
        self.write("accounts.toml", f'[team.sales_and_reports]\nkey_id = "k"\nissuer_id = "i"\nprivate_key = "{self.key}"\n'
                                    'vendor_number = "12345678"\n')
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.reports = Reports({(yesterday, "preorder"): [preorder("IT", "iPhone", 3), preorder("DE", "iPad", 1, 1)]})
        self.enterContext(mock.patch.object(asc.Connect, "download", lambda s, path, params: self.reports.download(path, params)))

    def test_reads_into_the_history_and_counts_once_when_read_again(self):
        code, out, err = run("sales", "acme", "--days", "3", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["totals"]["preorder"], {"units": 4, "cancelled": 1, "countries": {"IT": 3, "DE": 1}})
        # The next morning reads the same days again: still 4, not 8.
        run("sales", "acme", "--days", "3")
        rows = history.sales(history.connect(), ACME)
        self.assertEqual(sum(r["units"] for r in rows), 4)
        code, out, _ = run("sales", "acme", "--days", "3")
        self.assertIn("preorder: 4 (1 cancelled) — IT 3, DE 1", out)

    def test_without_the_reports_key_it_says_how_to_add_it(self):
        self.write("accounts.toml", '[team.developer]\nkey_id = "k"\nissuer_id = "i"\nkey = "keychain:x"\n')
        code, _, err = run("sales", "acme")
        self.assertEqual(code, 2)
        self.assertIn("no Sales and Reports key: asco setup-asc team --role sales-and-reports", err)


if __name__ == "__main__":
    unittest.main()
