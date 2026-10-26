"""asco/crashes.py without the network: crash logs in Apple's text format (one a real TestFlight log, trimmed), a
stand-in shaped like App Store Connect's answers, and an Organizer folder laid out the way Xcode leaves it."""
import datetime as dt
import json
import os
import tempfile
import unittest

from asco import analytics, crashes, history
from support import Home

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "fixtures", "allocation.crash")) as file:
    CRASH = file.read()
NOW = dt.datetime(2026, 10, 16, 21, 0, tzinfo=dt.timezone.utc)


def log(process="Acme", exception="EXC_CRASH (SIGABRT)", termination="SIGNAL 6 Abort trap: 6", specific="",
        backtrace=None, crashed=(), distributor="com.apple.AppStore", version="1.0.0 (367)", incident="",
        when="2026-10-15 11:33:28.0009 +0200"):
    """A crash log in Apple's text format, with the parts the parser reads."""
    def lines(frames):
        return "\n".join(f"{i:<3} {binary:<30}\t0x{0x180000000 + i * 64:016x} {symbol}" for i, (binary, symbol) in enumerate(frames))
    text = ((f"Incident Identifier: {incident}\n" if incident else "") +
            f"Distributor ID:      {distributor}\nHardware Model:      iPhone18,2\nProcess:             {process} [123]\n"
            f"Identifier:          com.example.acme\nVersion:             {version}\n\n"
            f"Date/Time:           {when}\nOS Version:          iPhone OS 27.2 (24B115)\n\n"
            f"Exception Type:  {exception}\nTermination Reason: {termination}\n")
    if specific:
        text += f"\nApplication Specific Information:\n{specific}\n"
    if backtrace:
        text += f"\nLast Exception Backtrace:\n{lines(backtrace)}\n"
    return text + f"\nThread 0 Crashed:\n{lines(crashed)}\n"


MAIN = [("Acme", "static AppDelegate.$main() + 28 (AcmeApp.swift:0)"), ("Acme", "main + 116")]
RETHROWN = [("libsystem_kernel.dylib", "__pthread_kill + 8"), ("libc++abi.dylib", "std::__terminate(void (*)()) + 16"),
            ("libobjc.A.dylib", "objc_exception_rethrow + 44"), ("CoreFoundation", "_CFRunLoopRunSpecificWithOptions + 344"),
            ("UIKitCore", "UIApplicationMain + 336 (:-1)")] + MAIN


def thrown(where):
    return log(specific="*** Terminating app due to uncaught exception 'NSRangeException', reason: '*** -[__NSArrayM objectAtIndex:]: index 5 beyond bounds [0 .. 2]'",
               backtrace=[("CoreFoundation", "__exceptionPreprocess + 164 (:-1)"), ("libobjc.A.dylib", "objc_exception_throw + 88 (:-1)"),
                          ("CoreFoundation", "-[__NSArrayM objectAtIndex:] + 300 (:-1)"), ("Acme", where)] + MAIN,
               crashed=RETHROWN)


def trap(message, line):
    return log(exception="EXC_BREAKPOINT (SIGTRAP)", termination="SIGNAL 5 Trace/BPT trap: 5", specific=f"Fatal error: {message}",
               crashed=[("libswiftCore.dylib", "_assertionFailure(_:_:file:line:flags:) + 172 (:-1)"),
                        ("Acme", f"RecipeStore.save(_:) + 412 (RecipeStore.swift:{line})")] + MAIN)


def system_crash(binary, symbol):
    return log(exception="EXC_BAD_ACCESS (SIGSEGV)", termination="SIGNAL 11 Segmentation fault: 11",
               crashed=[(binary, symbol), ("libdispatch.dylib", "_dispatch_call_block_and_release + 32 (:-1)")])


def unsymbolicated(load):
    return log(exception="EXC_BAD_ACCESS (SIGSEGV)", termination="SIGNAL 11 Segmentation fault: 11",
               crashed=[("Acme", f"0x{load:x} + 52496"), ("Acme", f"0x{load:x} + 1180")])


def signed(text):
    return crashes.key(crashes.signature(crashes.parse_crash(text)))


class Parsing(unittest.TestCase):
    def test_it_finds_the_apps_frame_and_the_cause(self):
        crash = crashes.parse_crash(CRASH)
        self.assertEqual((crash["version"], crash["distributor"]), ("0.3.0 (303)", "com.apple.TestFlight"))
        self.assertEqual(crash["exception"], "EXC_CRASH (SIGABRT)")
        self.assertEqual(crash["culprit"]["place"], "ThumbnailRenderer.swift:31")
        self.assertIn("abortAllocationFailure", crash["cause"])
        self.assertEqual(crashes.signature(crash),
                         "SIGABRT · swift_abortAllocationFailure · static ThumbnailRenderer.render(_:size:cached:scale:wantsAlpha:quality:)")

    def test_the_key_ignores_lines_and_builds(self):
        moved = CRASH.replace("ThumbnailRenderer.swift:31", "ThumbnailRenderer.swift:48").replace("0.3.0 (303)", "1.0.0 (367)")
        self.assertEqual(signed(moved), signed(CRASH))

    def test_an_exception_is_placed_where_it_was_thrown(self):
        crash = crashes.parse_crash(thrown("PagesSheet.move(_:) + 120 (PagesSheet.swift:88)"))
        self.assertEqual((crash["culprit"]["symbol"], crash["thrown"]), ("PagesSheet.move(_:)", "NSRangeException"))
        self.assertNotEqual(signed(thrown("PagesSheet.move(_:) + 120 (PagesSheet.swift:88)")),
                            signed(thrown("ShelfView.reload() + 64 (ShelfView.swift:40)")))

    def test_swift_traps_differ_by_message_not_by_numbers(self):
        self.assertNotEqual(signed(trap("Index out of range", 40)),
                            signed(trap("Unexpectedly found nil while unwrapping an Optional value", 88)))
        self.assertEqual(signed(trap("Index 5 out of range for count 3", 40)), signed(trap("Index 7 out of range for count 2", 52)))
        self.assertIn("Index # out of range", crashes.signature(crashes.parse_crash(trap("Index 5 out of range for count 3", 40))))

    def test_crashes_in_the_system_differ_by_where(self):
        layer = system_crash("QuartzCore", "CA::Layer::display() + 120 (:-1)")
        self.assertNotEqual(signed(layer), signed(system_crash("CloudKit", "-[CKOperation main] + 64 (:-1)")))
        self.assertIn("QuartzCore: CA::Layer::display()", crashes.signature(crashes.parse_crash(layer)))

    def test_an_unsymbolicated_crash_keeps_one_key_across_launches(self):
        first, second = unsymbolicated(0x104c3c000), unsymbolicated(0x1029a8000)
        self.assertEqual(signed(first), signed(second))
        self.assertTrue(crashes.parse_crash(first)["unsymbolicated"])

    def test_a_watchdog_kill_names_the_apps_frame(self):
        text = log(exception="EXC_CRASH (SIGKILL)", termination="FRONTBOARD 2343432205",
                   crashed=[("libsystem_kernel.dylib", "__psynch_mutexwait + 8"),
                            ("libsystem_pthread.dylib", "_pthread_mutex_firstfit_lock_wait + 84 (:-1)"),
                            ("Acme", "RecipeStore.load() + 200 (RecipeStore.swift:120)")] + MAIN)
        self.assertEqual(crashes.parse_crash(text)["culprit"]["symbol"], "RecipeStore.load()")


class StandIn:
    """Answers the report's calls the way App Store Connect did."""

    def __init__(self, submissions, diagnostics_status=404, crash_log=CRASH):
        self.submissions, self.diagnostics_status, self.crash_log = submissions, diagnostics_status, crash_log

    def get(self, path, params=None):
        if path == "v1/builds":
            return {"data": [
                {"id": "b367", "attributes": {"version": "367", "uploadedDate": "2026-10-16T13:20:10-07:00"},
                 "relationships": {"preReleaseVersion": {"data": {"type": "preReleaseVersions", "id": "v100"}}}},
                {"id": "b303", "attributes": {"version": "303", "uploadedDate": "2026-10-10T09:00:00-07:00"},
                 "relationships": {"preReleaseVersion": {"data": {"type": "preReleaseVersions", "id": "v030"}}}}],
                "included": [{"type": "preReleaseVersions", "id": "v100", "attributes": {"version": "1.0.0"}},
                             {"type": "preReleaseVersions", "id": "v030", "attributes": {"version": "0.3.0"}}]}
        if path.endswith("/appStoreVersions"):
            return {"data": [], "included": []}
        if path.endswith("/crashLog"):
            return {"data": {"attributes": {"logText": self.crash_log}}}
        if path == "v1/apps/9876543210/betaFeedbackCrashSubmissions":
            return {"data": self.submissions}
        raise AssertionError(path)

    def call(self, method, path, params=None, body=None):
        assert method == "GET" and path.endswith("/diagnosticSignatures"), path
        if self.diagnostics_status != 200:
            return self.diagnostics_status, {"errors": [{"title": "Not found" if self.diagnostics_status == 404 else "Error"}]}
        return 200, {"data": [{"id": "d-" + path.split("/")[2], "attributes": {
            "diagnosticType": "HANGS", "signature": "MediaPipeline.resizeNow", "weight": 12.5 if "b367" in path else 3.0,
            "insight": None}}]}


def submission(date, comment):
    return {"id": date, "attributes": {"createdDate": date, "comment": comment, "email": "tester@example.com",
                                       "deviceModel": "iPhone18_2", "osVersion": "27.0", "appUptimeInMilliseconds": 4000},
            "relationships": {"build": {"data": {"type": "builds", "id": "b303"}}}}


def report(stand_in, **options):
    return crashes.report(stand_in, 9876543210, None, now=NOW, **options)


class Report(unittest.TestCase):
    def test_the_same_crash_twice_is_one_problem(self):
        result = report(StandIn([submission("2026-10-13T19:32:48.184Z", "keeps crashing"),
                                 submission("2026-10-11T16:42:25.423Z", "again")]))
        [crash] = result["crashes"]
        self.assertEqual((crash["count"], crash["builds"], crash["channel"]), (2, ["0.3.0 (303)"], "TestFlight"))
        self.assertEqual([(r["comment"], r["source"]) for r in crash["reports"]],
                         [("keeps crashing", "feedback"), ("again", "feedback")])
        self.assertEqual(result["latest_build"], "1.0.0 (367)")

    def test_testers_addresses_stay_out(self):
        result = report(StandIn([submission("2026-10-13T19:32:48.184Z", "again")]))
        self.assertNotIn("tester@example.com", json.dumps(result, default=str))

    def test_older_reports_are_left_out(self):
        self.assertEqual(report(StandIn([submission("2026-09-20T10:00:00Z", "old")]))["crashes"], [])

    def test_a_build_without_diagnostics_is_none(self):
        self.assertEqual(report(StandIn([]))["diagnostics"], [])

    def test_one_hang_on_two_builds_is_one_problem(self):
        [hang] = report(StandIn([], diagnostics_status=200))["diagnostics"]
        self.assertEqual((hang["kind"], hang["builds"], hang["weight"]), ("hangs", ["0.3.0 (303)", "1.0.0 (367)"], 12.5))

    def test_an_error_reading_diagnostics_stops_the_report(self):
        with self.assertRaises(RuntimeError):
            report(StandIn([], diagnostics_status=500))


SHELF = [("Acme", "ShelfViewController.show(_:order:) + 88 (ShelfViewController.swift:212)")] + MAIN
ADDRESSES = [("Acme", "0x104c3c000 + 52496")] + MAIN


class Organizer(unittest.TestCase):
    """Xcode's Organizer folder: Products/<bundle ID>/Crashes/Points/<point>.xccrashpoint/Filters/<filter>/…"""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)

    def folder(self, *parts):
        path = os.path.join(self.root.name, "com.example.acme", "Crashes", *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def point(self, name, logs, filters=("Any-Any",), platform="iphoneos", per_period=(1, 2), refreshed="2026-10-16T10:50:30Z",
              beta=None, symbolicated=None):
        for which in filters:
            view = self.folder("Points", f"{name}.xccrashpoint", "Filters",
                               f"Filter_{name}-9876543210-com.example.acme-com.apple.platform.iphoneos-com.apple.platform.{platform}-{which}")
            with open(os.path.join(view, "PointInfo.json"), "w") as file:
                json.dump({"analyticsPointName": f"Acme: {name}"}, file)
            recent, year = per_period
            with open(os.path.join(view, "DistributionInfo.json"), "w") as file:
                json.dump({"header": {"lastRefresh": refreshed}, "body": {
                    "timeSeriesDistribution": {"timeDistributionMetaDatas": [
                        {"timePeriod": "last14Days", "subTotalBreakByTimePeriod": recent, "uniqueDeviceCountForTimePeriod": recent},
                        {"timePeriod": "last365Days", "subTotalBreakByTimePeriod": year, "uniqueDeviceCountForTimePeriod": year}]},
                    "appVersionDistribution": {"appVersionAndBuildMetaDatas": [{"timePeriod": "last365Days", "appVersionAndBuildDatas": [
                        {"appVersion": "1.0.0", "appBuild": "367", "value": year}]}]},
                    "osVersionDistribution": {"osVersionMetaDatas": [{"timePeriod": "last365Days", "osVersionDatas": [
                        {"osVersion": "iOS 27.2", "value": year}]}]},
                    "isBetaDistribution": {"isBetaMetaDatas": [{"timePeriod": "last365Days", "isBetaDatas":
                        [] if beta is None else [{"isBeta": beta, "value": year}]}]}}}, file)
            os.makedirs(os.path.join(view, "Logs", "LocallySymbolicated"), exist_ok=True)
            for index, text in enumerate(logs):
                with open(os.path.join(view, "Logs", f"2026-10-1{index}_log-{name}.crash"), "w") as file:
                    file.write(text)
            for index, text in (symbolicated or {}).items():
                with open(os.path.join(view, "Logs", "LocallySymbolicated", f"2026-10-1{index}_log-{name}.crash"), "w") as file:
                    file.write(text)

    def read(self, stand_in=None, now=NOW):
        return crashes.report(stand_in, 9876543210, "com.example.acme", now=now, root=self.root.name)

    def test_the_same_crash_on_the_app_store_and_on_testflight_is_one_problem(self):
        self.point("A", [log(crashed=SHELF, distributor="com.apple.TestFlight", version="1.1.0 (442)", incident="T1"),
                         # Apple had no dSYMs for the App Store build: the point's symbolicated log names it.
                         log(crashed=ADDRESSES, incident="S1"), log(crashed=ADDRESSES, incident="S2")])
        [crash] = self.read()["crashes"]
        self.assertEqual((crash["count"], crash["channel"]), (3, "App Store and TestFlight"))
        self.assertEqual(crash["signature"], "SIGABRT · ShelfViewController.show(_:order:)")
        self.assertEqual(crash["builds"], ["1.0.0 (367)", "1.1.0 (442)"])
        self.assertEqual(sorted(r.get("signed_by_point", False) for r in crash["reports"]), [False, True, True])

    def test_alone_in_its_point_an_unsymbolicated_log_keeps_its_own_key(self):
        self.point("A", [log(crashed=ADDRESSES, incident="S1")])
        [crash] = self.read()["crashes"]
        self.assertTrue(crash["unsymbolicated"])
        self.assertEqual(crash["key"], signed(log(crashed=ADDRESSES)))

    def test_one_incident_is_one_report_under_every_filter_and_copy(self):
        self.point("A", [log(crashed=ADDRESSES, incident="S1")], filters=("Any-Any", "1.0.0-Any"),
                   symbolicated={0: log(crashed=SHELF, incident="S1")})
        [crash] = self.read()["crashes"]
        self.assertEqual((crash["count"], crash["signature"]), (1, "SIGABRT · ShelfViewController.show(_:order:)"))

    def test_a_crash_testers_sent_counts_once(self):
        sent = log(crashed=SHELF, distributor="com.apple.TestFlight", incident="T1", when="2026-10-13 19:32:48.000 +0000")
        self.point("A", [sent])
        [crash] = self.read(StandIn([submission("2026-10-13T19:32:48.184Z", "again")], crash_log=sent))["crashes"]
        self.assertEqual([r["source"] for r in crash["reports"]], ["feedback"])

    def test_only_logs_of_the_window_are_reports(self):
        self.point("A", [log(crashed=SHELF, incident="old", when="2026-09-01 10:00:00.000 +0000"),
                         log(crashed=SHELF, incident="new", when="2026-10-15 10:00:00.000 +0000")])
        [crash] = self.read()["crashes"]
        self.assertEqual(crash["count"], 1)

    def test_a_mac_log_takes_its_channel_from_the_point(self):
        mac = log(crashed=SHELF, distributor="").replace("Distributor ID:      \n", "")
        self.point("A", [mac], platform="macosx", beta=True)
        [crash] = self.read()["crashes"]
        self.assertEqual(crash["channel"], "TestFlight")

    def test_points_carry_the_organizers_counts_and_their_logs_keys(self):
        self.point("A", [log(crashed=SHELF, incident="S1"), log(crashed=ADDRESSES, incident="S2")], per_period=(3, 5))
        self.point("B", [log(crashed=[("Acme", "RecipeStore.load() + 200 (RecipeStore.swift:120)")] + MAIN, incident="S3")],
                   platform="macosx")
        found = self.read()["organizer"]
        self.assertEqual((found["found"], found["refreshed"], found["age_days"], found["stale"]),
                         (True, "2026-10-16T10:50:30Z", 0, False))
        first, second = found["points"]
        self.assertEqual((first["crashes_14d"], first["crashes_365d"], first["devices_365d"]), (3, 5, 5))
        self.assertEqual((first["versions"], first["systems"]), ({"1.0.0 (367)": 5}, {"iOS 27.2": 5}))
        self.assertEqual(first["keys"], [signed(log(crashed=SHELF))])
        self.assertEqual(second["platform"], "macosx")

    def test_old_or_missing_organizer_data_says_so(self):
        self.point("A", [log(crashed=SHELF, incident="S1")], refreshed="2026-10-01T10:00:00Z")
        self.assertTrue(self.read()["organizer"]["stale"])
        missing = crashes.report(None, 1, "com.example.other", now=NOW, root=self.root.name)["organizer"]
        self.assertEqual((missing["found"], missing["refreshed"], missing["points"]), (False, None, []))


class Counts(Home):
    """The Analytics report App Crashes, read into the history like the other reports: a day from its latest instance."""

    def test_crashes_per_day_and_version_from_the_latest_instance(self):
        raw = lambda crashes_count: [{"Date": "2026-10-20", "App Apple Identifier": "9876543210", "App Version": "1.1.0",
                                      "Device": "iPhone", "Platform Version": "iOS 27.2", "Crashes": str(crashes_count),
                                      "Unique Devices": "2"},
                                     {"Date": "2026-10-20", "App Apple Identifier": "9876543210", "App Version": "1.1.0",
                                      "Device": "iPad", "Platform Version": "iPadOS 27.2", "Crashes": "1", "Unique Devices": "1"},
                                     {"Date": "2026-10-20", "App Apple Identifier": "1", "App Version": "9.0",
                                      "Device": "iPhone", "Platform Version": "iOS 27.2", "Crashes": "50", "Unique Devices": "9"}]
        database = history.connect()
        history.save_crash_counts(database, 9876543210, {"id": "i1", "day": "2026-10-21"}, "ONGOING",
                                  analytics.crash_rows(9876543210, raw(3)))
        # A later instance restates the day, corrected: it replaces the first, never adds to it.
        history.save_crash_counts(database, 9876543210, {"id": "i2", "day": "2026-10-22"}, "ONGOING",
                                  analytics.crash_rows(9876543210, raw(4)))
        self.assertEqual(history.crash_counts(database, 9876543210),
                         [{"day": "2026-10-20", "version": "1.1.0", "crashes": 5, "devices": 3}])
