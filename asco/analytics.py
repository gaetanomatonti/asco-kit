"""Impressions, product page views and taps from App Store Connect's Analytics Reports.

https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports
https://developer.apple.com/documentation/analytics-reports/app-store-discovery-and-engagement

- **Switching on (once per app):** report requests (`ONGOING`, every day from then on, and
  `ONE_TIME_SNAPSHOT`, the history back to January 2024) can only be created by an Admin key. `request()`
  does it with a temporary one, which is never stored. Apple stops a request nobody reads for long
  (`stoppedDueToInactivity`): the morning's `track` reads it daily, and `request()` makes a new one if needed.
- **Reading (every day):** the Sales and Reports key lists the request's reports, takes "App Store Discovery
  and Engagement" (standard, not detailed), its DAILY instances, and each instance's segments: gzipped,
  tab-separated files at presigned URLs (no Authorization header goes there).
- **Counting:** instances overlap. Each restates the last few days in full, corrected, so a day is read from
  the latest instance that has it, never summed across them (history.engagement). Seen on 2026-10-22: Oct 20
  was identical in the snapshot and in two ongoing instances, and again on 2026-10-24 with downloads (summing
  two instances made one launch 27 downloads instead of 19).
- **Downloads** come from "App Downloads Standard" (category COMMERCE): per day, source, territory and device,
  the download type (first-time, redownload, restore) and whether it fulfils a pre-order. At an app's release
  every pre-order becomes a download marked "Pre-order": counting those as new would count each pre-order twice.
- **Where people came from** is in the Detailed reports (engagement and downloads): the referring app or site
  ("Source Info", com.burbn.instagram) and the campaign of an App Store link (`ct=`). Apple leaves out rows
  under five people there, so they show the big sources only, and it makes them later than the standard ones.
"""
import gzip
import urllib.parse

from . import http
from .asc import errors, pages

REPORT = "App Store Discovery and Engagement"
CATEGORY = "APP_STORE_ENGAGEMENT"
# The other reports read, by the name history keeps them under: (category, Apple's report name).
ACQUISITION = {"downloads": ("COMMERCE", "App Downloads Standard"),
               "downloads_detailed": ("COMMERCE", "App Downloads Detailed"),
               "engagement_detailed": (CATEGORY, REPORT + " Detailed")}
# What people do after the download: sessions with the day the app was downloaded (so how long people keep
# opening it), installs and deletions. Only devices whose owner shares analytics with developers.
USAGE = {"sessions": ("APP_USAGE", "App Sessions Standard"),
         "installs": ("APP_USAGE", "App Store Installation and Deletion Standard")}
# App Store crashes per day, version, device and system (asco/crashes.py has the logs).
CRASHES = ("APP_USAGE", "App Crashes")
# The columns kept, from the standard report.
FIELDS = ("Date", "App Apple Identifier", "Event", "Page Type", "Source Type", "Engagement Type", "Device",
          "Territory", "Counts", "Unique Counts")


def requests(client, app_id):
    """[{id, accessType, stopped}] of the app's report requests."""
    body = client.get(f"v1/apps/{app_id}/analyticsReportRequests",
                      {"fields[analyticsReportRequests]": "accessType,stoppedDueToInactivity", "limit": 50})
    return [{"id": item["id"], "accessType": item["attributes"].get("accessType"),
             "stopped": bool(item["attributes"].get("stoppedDueToInactivity"))} for item in body.get("data", [])]


def request(client, app_id):
    """Creates what's missing: an active ONGOING request, and a ONE_TIME_SNAPSHOT if there never was one.
    Returns [(accessType, "created" | "already there")]."""
    existing = requests(client, app_id)
    out = []
    for access, needed in (("ONGOING", not any(r["accessType"] == "ONGOING" and not r["stopped"] for r in existing)),
                           ("ONE_TIME_SNAPSHOT", not any(r["accessType"] == "ONE_TIME_SNAPSHOT" for r in existing))):
        if not needed:
            out.append((access, "already there"))
            continue
        status, body = client.call("POST", "v1/analyticsReportRequests", body={"data": {
            "type": "analyticsReportRequests", "attributes": {"accessType": access},
            "relationships": {"app": {"data": {"type": "apps", "id": str(app_id)}}}}})
        if status != 201:
            raise RuntimeError(f"creating the {access} report request: {status} {errors(body)}")
        out.append((access, "created"))
    return out


def items(client, path, params):
    """Every item of an App Store Connect list, all pages."""
    return [item for body in pages(client, path, params) for item in body.get("data", [])]


def reports(client, request_id):
    """(the standard Discovery and Engagement report's id or None, {name: id} of the ACQUISITION and USAGE reports
    and "crashes") Apple has made for the request so far: each category listed once."""
    engagement, found = None, {}
    for category in sorted({CATEGORY, CRASHES[0]} | {category for category, _ in ACQUISITION.values()}):
        for item in items(client, f"v1/analyticsReportRequests/{request_id}/reports",
                          {"filter[category]": category, "limit": 200}):
            name = item["attributes"].get("name") or ""
            if category == CATEGORY and name.startswith(REPORT) and "Detailed" not in name:
                engagement = item["id"]
            found.update({key: item["id"] for key, (_, title) in ACQUISITION.items() if name == title})
            found.update({key: item["id"] for key, (kind, title) in USAGE.items() if (category, name) == (kind, title)})
            if (category, name) == CRASHES:
                found["crashes"] = item["id"]
    return engagement, found


def instances(client, report_id):
    """[{id, day}] of the report's DAILY instances."""
    return [{"id": item["id"], "day": item["attributes"].get("processingDate")}
            for item in items(client, f"v1/analyticsReports/{report_id}/instances",
                              {"filter[granularity]": "DAILY", "limit": 200})]


def segment_urls(client, instance_id):
    return [item["attributes"]["url"] for item in items(client, f"v1/analyticsReportInstances/{instance_id}/segments",
                                                        {"limit": 200}) if item["attributes"].get("url")]


def download(url, opener=None):
    """A segment's rows. Presigned URL from Apple's own answer: https only, and no credentials go with it."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise RuntimeError(f"segment URL isn't https: {url[:60]}")
    response = http.call(opener or http.default_opener(), "GET", url, raw=True)
    if response.status != 200:
        raise RuntimeError(f"segment download: {response.status}")
    return parse_table(response.body)


def parse_table(data):
    """A report file's rows as dicts: gzipped or not, tab- or comma-separated, the first line the header."""
    text = (gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data).decode("utf-8-sig")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    separator = "\t" if "\t" in lines[0] else ","
    header = [h.strip().strip('"') for h in lines[0].split(separator)]
    return [dict(zip(header, (v.strip().strip('"') for v in line.split(separator)))) for line in lines[1:]]


def number(text):
    try:
        return int(float(text or 0))
    except ValueError:
        return 0


def rows_for(app_id, raw_rows):
    """The app's rows, with the kept fields and numbers as numbers."""
    out = []
    for row in raw_rows:
        if str(row.get("App Apple Identifier")) != str(app_id):
            continue
        out.append({"day": row.get("Date"), "event": row.get("Event"), "page": row.get("Page Type") or "",
                    "source": row.get("Source Type") or "", "engagement": row.get("Engagement Type") or "",
                    "device": row.get("Device") or "", "territory": row.get("Territory") or "",
                    "counts": number(row.get("Counts")), "unique": number(row.get("Unique Counts"))})
    return out


def acquisition_rows(app_id, raw_rows):
    """The app's rows of a downloads or detailed report: `event` is the engagement event (Impression, Page view,
    Tap) or the download type; `preorder` marks a download that fulfils a pre-order."""
    out = []
    for row in raw_rows:
        if str(row.get("App Apple Identifier")) != str(app_id):
            continue
        out.append({"day": row.get("Date"), "event": row.get("Event") or row.get("Download Type") or "",
                    "engagement": row.get("Engagement Type") or "", "preorder": row.get("Pre-Order") == "Pre-order",
                    "source": row.get("Source Type") or "", "source_info": row.get("Source Info") or "",
                    "campaign": row.get("Campaign") or "", "page": row.get("Page Type") or "",
                    "device": row.get("Device") or "", "territory": row.get("Territory") or "",
                    "counts": number(row.get("Counts"))})
    return out


def crash_rows(app_id, raw_rows):
    """The app's rows of the App Crashes report: per day, version, device and system, crashes and devices."""
    return [{"day": row.get("Date"), "version": row.get("App Version") or "", "device": row.get("Device") or "",
             "system": row.get("Platform Version") or "", "crashes": number(row.get("Crashes")),
             "devices": number(row.get("Unique Devices"))}
            for row in raw_rows if str(row.get("App Apple Identifier")) == str(app_id)]


def session_rows(app_id, raw_rows):
    """The app's rows of the App Sessions report: per day, version, device, where the download came from, the day
    of the download and the territory: sessions, their seconds in total, and devices."""
    return [{"day": row.get("Date"), "version": row.get("App Version") or "", "device": row.get("Device") or "",
             "source": row.get("Source Type") or "", "download_day": row.get("App Download Date") or "",
             "territory": row.get("Territory") or "", "sessions": number(row.get("Sessions")),
             "seconds": number(row.get("Total Session Duration")), "devices": number(row.get("Unique Devices"))}
            for row in raw_rows if str(row.get("App Apple Identifier")) == str(app_id)]


def install_rows(app_id, raw_rows):
    """The app's rows of the Installation and Deletion report: `event` is Install or Delete, `kind` the download
    type of an install (first-time download, redownload, update, restore)."""
    return [{"day": row.get("Date"), "event": row.get("Event") or "", "kind": row.get("Download Type") or "",
             "version": row.get("App Version") or "", "device": row.get("Device") or "",
             "source": row.get("Source Type") or "", "download_day": row.get("App Download Date") or "",
             "territory": row.get("Territory") or "", "counts": number(row.get("Counts")),
             "devices": number(row.get("Unique Devices"))}
            for row in raw_rows if str(row.get("App Apple Identifier")) == str(app_id)]
