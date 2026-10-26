"""Pre-orders and downloads from App Store Connect's daily Sales and Trends reports (the Sales and Reports key).

Two reports, one a day each, published the day after (about 8:00 Pacific); a day with nothing to report
answers 404:

- PRE_ORDER SUMMARY (version 1_0): per country and device, `Ordered` and `Cancelled` that day.
- SALES SUMMARY (version 1_1): per country, device and product type, `Units`. Product types starting with 1
  are first downloads (1, 1F universal, 1T iPad), 3 re-downloads, 7 updates; in-app purchases have others.

https://developer.apple.com/documentation/appstoreconnectapi/download-sales-and-trends-reports
"""
import datetime as dt

from .analytics import number, parse_table
from .asc import errors

REPORTS = {"preorder": ("PRE_ORDER", "1_0"), "sales": ("SALES", "1_1")}
KINDS = {"1": "download", "3": "redownload", "7": "update"}


def report(client, vendor_number, report_type, day):
    """The report's rows as dicts, or [] for a day Apple has nothing for (404)."""
    name, version = REPORTS[report_type]
    status, body = client.download("v1/salesReports", {
        "filter[frequency]": "DAILY", "filter[reportType]": name, "filter[reportSubType]": "SUMMARY",
        "filter[vendorNumber]": vendor_number, "filter[reportDate]": day, "filter[version]": version})
    if status == 404:
        return []
    if status != 200:
        raise RuntimeError(f"{name} report for {day}: {status} {errors(body)}")
    return parse_table(body)


def rows_for(app_id, day, preorders, sales):
    """One app's rows of a day: [{day, kind, country, device, units, cancelled}]. Kinds: preorder, download,
    redownload, update."""
    out = []
    for row in preorders:
        if row.get("Apple Identifier") == str(app_id):
            out.append({"day": day, "kind": "preorder", "country": row.get("Country Code"), "device": row.get("Device"),
                        "units": number(row.get("Ordered")), "cancelled": number(row.get("Cancelled"))})
    for row in sales:
        kind = KINDS.get((row.get("Product Type Identifier") or " ")[0])
        if row.get("Apple Identifier") == str(app_id) and kind:
            out.append({"day": day, "kind": kind, "country": row.get("Country Code"), "device": row.get("Device"),
                        "units": number(row.get("Units")), "cancelled": 0})
    return out


def fetch(client, vendor_number, app_id, days, today=None):
    """The app's rows for the last `days` days before today (today's reports don't exist yet)."""
    today = today or dt.date.today()
    out = []
    for back in range(1, days + 1):
        day = (today - dt.timedelta(days=back)).isoformat()
        out += rows_for(app_id, day, report(client, vendor_number, "preorder", day),
                        report(client, vendor_number, "sales", day))
    return out
