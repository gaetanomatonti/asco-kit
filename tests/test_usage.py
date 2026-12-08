"""What people do after the download (asco/analytics.py's usage reports, history.usage and history.retention)."""
import unittest

from asco import analytics, history
from support import Home

ACME = 9876543210


def session(day, downloaded, devices, sessions, seconds, source="App Store search"):
    return {"Date": day, "App Apple Identifier": str(ACME), "App Version": "1.0", "Device": "iPhone",
            "Source Type": source, "App Download Date": downloaded, "Territory": "IT", "Sessions": str(sessions),
            "Total Session Duration": str(seconds), "Unique Devices": str(devices)}


def install(day, event, kind, devices):
    return {"Date": day, "App Apple Identifier": str(ACME), "Event": event, "Download Type": kind, "App Version": "1.0",
            "Device": "iPhone", "Source Type": "App Store search", "App Download Date": "", "Territory": "IT",
            "Counts": str(devices), "Unique Devices": str(devices)}


class Usage(Home):
    def save(self, database, instance, day, report, rows):
        parse = analytics.session_rows if report == "sessions" else analytics.install_rows
        history.save_usage(database, ACME, {"id": instance, "day": day}, "ONGOING", report, parse(ACME, rows))

    def test_rows_of_other_apps_are_left_out(self):
        rows = analytics.session_rows(ACME, [session("2026-10-23", "2026-10-22", 5, 9, 900),
                                             {**session("2026-10-23", "2026-10-22", 7, 7, 7), "App Apple Identifier": "1"}])
        self.assertEqual([(r["devices"], r["sessions"], r["seconds"], r["download_day"]) for r in rows],
                         [(5, 9, 900, "2026-10-22")])

    def test_each_day_from_its_latest_instance_with_installs_and_deletions(self):
        database = history.connect()
        first = [session("2026-10-23", "2026-10-22", 5, 9, 900)]
        # The next instance restates the 23rd, corrected, and adds the 24th.
        self.save(database, "s-24", "2026-10-24", "sessions", first)
        self.save(database, "s-25", "2026-10-25", "sessions", [
            session("2026-10-23", "2026-10-22", 6, 10, 1000), session("2026-10-24", "2026-10-22", 5, 5, 300),
            session("2026-10-24", "2026-10-24", 7, 14, 700, source="App referrer")])
        self.save(database, "i-25", "2026-10-25", "installs", [
            install("2026-10-24", "Install", "First-time download", 7), install("2026-10-24", "Install", "Manual update", 30),
            install("2026-10-24", "Install", "Redownload", 1), install("2026-10-24", "Delete", "", 2)])
        days = {row["day"]: row for row in history.usage(database, ACME)}
        self.assertEqual((days["2026-10-23"]["active_devices"], days["2026-10-23"]["sessions"]), (6, 10))
        # Updates aren't installs: only first-time downloads and redownloads.
        self.assertEqual(days["2026-10-24"], {"day": "2026-10-24", "active_devices": 12, "sessions": 19, "seconds": 1000,
                                              "installs": 8, "deletions": 2})
        by_source = history.usage(database, ACME, by="source")
        self.assertIn(("2026-10-24", "App referrer", 7), [(r["day"], r["source"], r["active_devices"]) for r in by_source])

    def test_use_by_how_long_ago_the_app_was_downloaded(self):
        database = history.connect()
        self.save(database, "s-1", "2026-11-25", "sessions", [
            session("2026-10-23", "2026-10-23", 8, 20, 2000), session("2026-10-25", "2026-10-23", 5, 6, 600),
            session("2026-11-01", "2026-10-23", 5, 5, 500), session("2026-11-24", "2026-10-23", 5, 7, 700),
            session("2026-11-24", "", 6, 6, 60)])
        ages = {row["age"]: (row["device_days"], row["sessions"]) for row in history.retention(database, ACME)}
        self.assertEqual(ages, {"day 0": (8, 20), "days 1-6": (5, 6), "days 7-29": (5, 5), "day 30+": (5, 7),
                                "unknown": (6, 6)})

    def test_an_unknown_split_is_refused(self):
        with self.assertRaises(ValueError):
            history.usage(history.connect(), ACME, by="day; DROP TABLE sessions")


if __name__ == "__main__":
    unittest.main()
