"""What breaks on people's devices, for one app, grouped by signature (`asco crashes`).

- **Crashes**, one list for every place they're read from, each report with its `channel` (App Store, TestFlight)
  and `source`:
  - `feedback`: the crashes testers send with TestFlight feedback, with their logs, from App Store Connect (any
    reading key). Testers' addresses are left out; their comments are kept.
  - `organizer`: App Store Connect's API has no crash logs from the App Store. Xcode's Organizer downloads them (and
    TestFlight's), with its own counts per period, version and system, and keeps them in
    ~/Library/Developer/Xcode/Products/<bundle ID>/Crashes, read here as Xcode left it: opening Window → Organizer →
    Crashes on the app refreshes it (`organizer.refreshed`, `age_days`).
- **Diagnostics** (App Store Connect): the hang, launch and disk write signatures Apple computes per build, for the
  LATEST_BUILDS latest builds and the one on the App Store, whatever their age. Apple's API has no crashes among
  them (its diagnostic types are HANGS, LAUNCHES and DISK_WRITES).
- How many App Store crashes per day, version, device and system: the Analytics report "App Crashes"
  (asco/analytics.py), read by `track` into the history.

Each problem has a `key`: a short hash of its signature, which covers the signal; the exception or runtime
trap; its message without numbers or quoted names; and the app's first frame with a source file, or the
system's frame when none of the app's is there. It leaves out line numbers and the build, so the same crash on a
later build, or in another place it was read from, has the same key. Unsymbolicated frames never make the key.
"""
import datetime as dt
import glob
import hashlib
import json
import os
import re

from .asc import errors, pages

ORGANIZER = "~/Library/Developer/Xcode/Products"
# Diagnostics are read for this many of the latest builds, whatever their age, and for the build on the App
# Store: Apple computes them over days, and the live build matters for weeks.
LATEST_BUILDS = 5
# Past this, what the Organizer left on disk is said to be old.
STALE_DAYS = 3

# Frames of the crash machinery itself: killing the process, raising and rethrowing. They say how it died,
# not where, so they're skipped when looking for the place.
MACHINERY = ("__pthread_kill", "pthread_kill", "abort", "__abort", "__exceptionPreprocess",
             "objc_exception_throw", "objc_exception_rethrow", "__cxa_throw", "__cxa_rethrow",
             "std::__terminate", "_objc_terminate", "swift::fatalError", "_assertionFailure",
             "swift_unexpectedError", "swift::swift_abortAllocationFailure", "swift_slowAlloc")
# Runtime frames that name the cause, most specific first.
CAUSES = ("abortAllocationFailure", "unexpectedError", "assertionFailure", "preconditionFailure",
          "swift_deallocClassInstance", "fatalError")
# The program's way in: never the place a crash is about.
ENTRY = re.compile(r"^(main|(?:specialized )?static \w+\.(?:\$)?main\(\).*)$")
UNSYMBOLICATED = re.compile(r"^0x[0-9a-fA-F]+(?: \+ \d+)?$")
FRAME = re.compile(r"^\d+\s+(?P<binary>\S+)\s+0x[0-9a-fA-F]+\s+(?P<symbol>.*?)(?: \+ \d+)?(?: \((?P<place>[^()]*)\))?$")
SYSTEM_PLUMBING = ("libsystem_kernel.dylib", "libsystem_pthread.dylib", "libsystem_c.dylib", "libdyld.dylib", "dyld")


def frames_in(block):
    frames = []
    for line in block.splitlines():
        match = FRAME.match(line.strip())
        if match:
            frames.append({"binary": match["binary"], "symbol": match["symbol"].strip(), "place": match["place"] or ""})
    return frames


def block(text, title):
    """The frames under a heading like "Thread 3 Crashed:" or "Last Exception Backtrace:"."""
    found = re.search(rf"^{title}\n((?:.+\n?)+)", text, re.M)
    return frames_in(found.group(1)) if found else []


def plain(message):
    """A message without what changes between occurrences (numbers, addresses, ids, quoted names), so the same
    trap reads the same each time."""
    message = re.sub(r"0x[0-9a-fA-F]+|[0-9A-Fa-f]{8}-[0-9A-Fa-f-]{27}|\d+", "#", message)
    message = re.sub(r"'[^']*'|\"[^\"]*\"", "'…'", message)
    return re.sub(r"\s+", " ", message).strip()[:120]


def parse_crash(text):
    """The parts of an Apple crash log a signature needs: how it died, the message if there is one, the place
    in the app's code (or, when none of its frames is there, the system's), the frames, and where it ran."""
    header = dict(re.findall(r"^([A-Za-z ]+):\s+(.*)$", text.split("\n\n", 1)[0], re.M))
    process = header.get("Process", "").split(" [")[0]
    field = lambda name: (re.search(rf"^{name}:\s+(.*)$", text, re.M) or [None, ""])[1].strip()
    thrown = re.search(r"uncaught exception '([^']+)', reason: '(.*?)'(?:\n|$)", text)
    trap = re.search(r"^(?:Exception Reason:\s*)?((?:Fatal error|Precondition failed|Assertion failed)(?: in [^:]*)?): (.*)$", text, re.M)
    reason = field("Exception Reason")
    message = thrown.group(2) if thrown else trap.group(2) if trap else reason

    # An uncaught exception's own backtrace says where it was thrown; the crashed thread then only shows it
    # being rethrown up to main.
    frames = block(text, "Last Exception Backtrace:") or block(text, r"Thread \d+ Crashed:")
    unsymbolicated = any(f["binary"] == process and UNSYMBOLICATED.match(f["symbol"]) for f in frames)
    useful = [f for f in frames if not f["symbol"].startswith(MACHINERY) and not UNSYMBOLICATED.match(f["symbol"])]
    ours = [f for f in useful if f["binary"] == process and not ENTRY.match(f["symbol"])]
    culprit = next((f for f in ours if f["place"] and "<compiler-generated>" not in f["place"] and f["place"] != ":-1"),
                   ours[0] if ours else None)
    # With none of the app's frames in the way, the first frame left is the system's place: a crash in Core
    # Animation and one in CloudKit are different problems.
    system = None if culprit else next((f for f in useful if not ENTRY.match(f["symbol"])
                                        and f["binary"] not in SYSTEM_PLUMBING), None)
    above = frames[:frames.index(culprit)] if culprit else frames
    telling = [f["symbol"] for words in CAUSES for f in above if f["binary"] != process and words in f["symbol"]]
    return {
        "version": header.get("Version", ""),
        "distributor": header.get("Distributor ID", ""),
        "device": header.get("Hardware Model", ""),
        "system": field("OS Version"),
        "incident": field("Incident Identifier"),
        "when": logged_at(text),
        "exception": field("Exception Type"),
        "termination": field("Termination Reason"),
        "thrown": thrown.group(1) if thrown else "",
        "message": message.strip(),
        "cause": telling[0] if telling else "",
        "culprit": culprit,
        "system_frame": system,
        "unsymbolicated": unsymbolicated,
        "frames": [f"{f['binary']}: {f['symbol']}" + (f" ({f['place']})" if f["place"] and f["place"] != ":-1" else "")
                   for f in frames[:24]],
    }


def logged_at(text):
    found = re.search(r"^Date/Time:\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.\d+)? ([+-]\d{4})", text, re.M)
    return dt.datetime.strptime(f"{found[1]} {found[2]}", "%Y-%m-%d %H:%M:%S %z") if found else None


def signature(crash):
    signal = crash["exception"].split(" (")[-1].rstrip(")") or crash["exception"]
    how = crash["thrown"] or re.sub(r"\(.*\)", "", crash["cause"]).strip().split("::")[-1]
    if crash["culprit"]:
        where = re.sub(r"^specialized ", "", crash["culprit"]["symbol"])
    elif crash["system_frame"]:
        where = f"{crash['system_frame']['binary']}: {re.sub(r'^specialized ', '', crash['system_frame']['symbol'])}"
    else:
        where = "unsymbolicated" if crash["unsymbolicated"] else "no frame"
    return " · ".join(part for part in (signal, how, plain(crash["message"]), where) if part)


def key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:10]


def described(crash):
    """What a report shows of a parsed crash."""
    return {field: crash[field] for field in ("exception", "termination", "thrown", "message", "culprit", "system_frame",
                                              "unsymbolicated", "frames")}


# App Store Connect


def builds(client, app_id):
    """({build id: "1.2.0 (496)"}, [ids to read diagnostics for], the App Store build's name or None)."""
    body = client.get("v1/builds", {"filter[app]": app_id, "sort": "-uploadedDate", "limit": 50,
                                    "include": "preReleaseVersion", "fields[builds]": "version,uploadedDate,preReleaseVersion",
                                    "fields[preReleaseVersions]": "version"})
    versions = {item["id"]: item["attributes"]["version"] for item in body.get("included", [])}
    names = {}
    for build in body.get("data", []):
        version = versions.get((((build.get("relationships") or {}).get("preReleaseVersion") or {}).get("data") or {}).get("id"), "")
        names[build["id"]] = f"{version} ({build['attributes']['version']})".strip()
    watched = [build["id"] for build in body.get("data", [])[:LATEST_BUILDS]]
    live = client.get(f"v1/apps/{app_id}/appStoreVersions", {"filter[appStoreState]": "READY_FOR_SALE",
                                                             "include": "build", "limit": 1})
    live_build = None
    for item in live.get("included", []):
        if item["type"] == "builds":
            names.setdefault(item["id"], (item.get("attributes") or {}).get("version", item["id"]))
            live_build = names[item["id"]]
            if item["id"] not in watched:
                watched.append(item["id"])
    return names, watched, live_build


def feedback(client, app_id, names, start):
    """The crashes testers sent with feedback since `start`, newest first, as logs (see logs_from)."""
    found = []
    for body in pages(client, f"v1/apps/{app_id}/betaFeedbackCrashSubmissions",
                      {"sort": "-createdDate", "limit": 50, "include": "build"}):
        fresh = [s for s in body.get("data", [])
                 if dt.datetime.fromisoformat(s["attributes"]["createdDate"].replace("Z", "+00:00")) >= start]
        for submission in fresh:
            attributes = submission["attributes"]
            text = client.get(f"v1/betaFeedbackCrashSubmissions/{submission['id']}/crashLog")["data"]["attributes"]["logText"]
            crash = parse_crash(text)
            build_id = (((submission.get("relationships") or {}).get("build") or {}).get("data") or {}).get("id")
            found.append({"incident": crash["incident"], "crash": crash, "signature": signature(crash),
                          "channel": "TestFlight", "build": names.get(build_id, crash["version"]),
                          "device": attributes.get("deviceModel") or "", "system": attributes.get("osVersion") or "",
                          # The tester's own words help; their address stays out.
                          "report": {"date": attributes["createdDate"], "channel": "TestFlight", "source": "feedback",
                                     "comment": (attributes.get("comment") or "").strip(),
                                     "uptime_ms": attributes.get("appUptimeInMilliseconds")}})
        # Newest first: once a page ends before `start`, the next ones are older still.
        if len(fresh) < len(body.get("data", [])):
            break
    return found


def signatures(client, build_id):
    """A build's diagnostic signatures, all pages; none when App Store Connect has none for it (a 404)."""
    path = f"v1/builds/{build_id}/diagnosticSignatures"
    status, body = client.call("GET", path, {"limit": 50})
    if status == 404:
        return []
    if status != 200:
        raise RuntimeError(f"GET {path}: {status} {errors(body)}")
    items = list(body.get("data", []))
    following = (body.get("links") or {}).get("next")
    if following:
        items += [item for page in pages(client, following) for item in page.get("data", [])]
    return items


def diagnostics(client, names, watched):
    """Hang, launch and disk write signatures for the watched builds, one problem per key, heaviest first."""
    problems = {}
    for build_id in watched:
        build = names.get(build_id, build_id)
        for item in signatures(client, build_id):
            attributes = item["attributes"]
            text = f"{attributes.get('diagnosticType')} · {attributes.get('signature')}"
            entry = problems.setdefault(key(text), {"key": key(text), "kind": (attributes.get("diagnosticType") or "").lower(),
                                                    "signature": text, "insight": attributes.get("insight"),
                                                    "weight": 0, "builds": set(), "ids": {}})
            entry["builds"].add(build)
            entry["weight"] = max(entry["weight"], attributes.get("weight") or 0)
            entry["ids"][build] = item["id"]  # for its logs: v1/diagnosticSignatures/{id}/logs
    for entry in problems.values():
        entry["builds"] = sorted(entry["builds"])
    return sorted(problems.values(), key=lambda e: -e["weight"])


# Xcode's Organizer

CHANNELS = {"com.apple.AppStore": "App Store", "com.apple.TestFlight": "TestFlight"}


def read_json(path):
    try:
        with open(path) as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def beta_in(view):
    """Whether the Organizer counts a crash point as beta (TestFlight), from its distribution; None when it doesn't
    say or says both. Mac logs carry no Distributor ID, so this is their only channel."""
    periods = (((read_json(os.path.join(view, "DistributionInfo.json")).get("body") or {}).get("isBetaDistribution") or {})
               .get("isBetaMetaDatas") or [])
    seen = {data.get("isBeta") for period in periods for data in period.get("isBetaDatas") or []}
    return seen.pop() if len(seen) == 1 else None


def organizer_logs(folder):
    """Every crash log in the Organizer's folder, once per incident, newest first. The same log sits under each
    filter the Organizer was opened with (all versions, one version), and again under Logs/LocallySymbolicated once
    Xcode symbolicated it here: the symbolicated copy wins.

    Apple symbolicates only builds whose dSYMs it has, so an App Store log can come with none of the app's frames.
    The Organizer groups logs by crash point: an unsymbolicated log takes the signature of the symbolicated ones in
    its point with the same signal (`signed_by_point`), so the same crash on the App Store and on TestFlight is one
    key. Alone in its point, it keeps its own."""
    copies = [(path, point, view)
              for logs in (os.path.join("Logs", "LocallySymbolicated"), "Logs")
              for point in sorted(glob.glob(os.path.join(folder, "Points", "*.xccrashpoint")))
              for view in sorted(glob.glob(os.path.join(point, "Filters", "*")))
              for path in sorted(glob.glob(os.path.join(view, logs, "*.crash")))]
    found = {}
    for path, point, view in copies:
        with open(path, errors="replace") as file:
            crash = parse_crash(file.read())
        incident = crash["incident"] or os.path.basename(path)
        if incident in found:
            found[incident]["points"].add(os.path.basename(point).split(".")[0])  # listed under another point too
            continue
        channel = (CHANNELS.get(crash["distributor"]) or crash["distributor"]
                   or {True: "TestFlight", False: "App Store"}.get(beta_in(view), "unknown"))
        found[incident] = {"incident": incident, "crash": crash, "signature": signature(crash), "channel": channel,
                           "point": os.path.basename(point).split(".")[0], "build": crash["version"],
                           "points": {os.path.basename(point).split(".")[0]},
                           "device": crash["device"].replace(",", "_") or "Mac",
                           "system": re.sub(r"^(iPhone OS|iPadOS|iOS) ", "", re.sub(r"\s*\(.*\)$", "", crash["system"])),
                           "report": {"date": crash["when"].isoformat() if crash["when"] else "", "channel": channel,
                                      "source": "organizer", "build": crash["version"],
                                      "organizer_point": os.path.basename(point).split(".")[0]}}
    for entry in found.values():
        crash = entry["crash"]
        if crash["culprit"] or not crash["unsymbolicated"]:
            continue
        kin = [other["signature"] for other in found.values() if other["point"] == entry["point"]
               and other["crash"]["culprit"] and other["crash"]["exception"] == crash["exception"]]
        if kin:
            entry["signature"] = max(set(kin), key=kin.count)
            entry["report"]["signed_by_point"] = True
    return sorted(found.values(), key=lambda entry: entry["report"]["date"], reverse=True)


def organizer_points(folder, logs):
    """The Organizer's own count of each crash point (it counts every crash, not only the logs it downloaded): over
    the last 14 and 365 days, crashes and devices, and the versions and systems; `keys`, its logs' keys, most
    logs first (the Organizer can put two crashes in one point, "NO_CRASH_STACK" among them)."""
    keys = {}
    for entry in logs:
        for point in entry["points"]:
            keys.setdefault(point, []).append(key(entry["signature"]))
    points = []
    for view in sorted(glob.glob(os.path.join(folder, "Points", "*.xccrashpoint", "Filters", "*-Any-Any"))):
        point = os.path.basename(os.path.dirname(os.path.dirname(view))).split(".")[0]
        body = read_json(os.path.join(view, "DistributionInfo.json")).get("body") or {}
        periods = {m.get("timePeriod"): m for m in (body.get("timeSeriesDistribution") or {}).get("timeDistributionMetaDatas", [])}
        spread = lambda name, items, label: {
            label(d): d.get("value", 0) for m in (body.get(name) or {}).get(items + "MetaDatas", [])
            if m.get("timePeriod") == "last365Days" for d in m.get(items + "Datas", [])}
        point_keys = keys.get(point, [])
        points.append({
            "point": point, "keys": sorted(set(point_keys), key=lambda k: (-point_keys.count(k), k)),
            "organizer_name": read_json(os.path.join(view, "PointInfo.json")).get("analyticsPointName", ""),
            "platform": view.rsplit("-", 3)[-3].rsplit(".", 1)[-1],  # …-com.apple.platform.macosx-Any-Any → macosx
            **{f"crashes_{days}d": periods.get(f"last{days}Days", {}).get("subTotalBreakByTimePeriod", 0) for days in (14, 365)},
            **{f"devices_{days}d": periods.get(f"last{days}Days", {}).get("uniqueDeviceCountForTimePeriod", 0) for days in (14, 365)},
            "versions": spread("appVersionDistribution", "appVersionAndBuild", lambda d: f"{d.get('appVersion')} ({d.get('appBuild')})"),
            "systems": spread("osVersionDistribution", "osVersion", lambda d: d.get("osVersion")),
        })
    return sorted(points, key=lambda p: (-p["crashes_14d"], -p["crashes_365d"]))


def organizer_refreshed(folder):
    """When the Organizer last downloaded crashes: the newest date its lists and points keep."""
    listed = read_json(os.path.join(folder, "ListablePoints.json")).get("recentItems", [])
    dates = [((item.get("value") or {}).get("header") or {}).get("refreshDate") for item in listed]
    dates += [(read_json(path).get("header") or {}).get("lastRefresh")
              for path in glob.glob(os.path.join(folder, "Points", "*", "Filters", "*", "DistributionInfo.json"))]
    return max((date for date in dates if date), default=None)


def problems_from(logs):
    """Crash logs (feedback's and the Organizer's) as problems, one per key: channels, builds, devices, systems and
    reports. A problem shows the app's frames when any of its logs has them."""
    problems = {}
    for entry in logs:
        text = entry["signature"]
        problem = problems.setdefault(key(text), {"key": key(text), "signature": text, **described(entry["crash"]),
                                                  "channels": set(), "builds": set(), "devices": set(), "systems": set(),
                                                  "reports": []})
        if entry["crash"]["culprit"] and not problem.get("culprit"):
            problem.update(described(entry["crash"]))
        problem["channels"].add(entry["channel"])
        for field in ("build", "device", "system"):
            problem[field + "s"].add(entry[field])
        problem["reports"].append(entry["report"])
    for problem in problems.values():
        problem["channel"] = " and ".join(sorted(problem.pop("channels")))
        for field in ("builds", "devices", "systems"):
            problem[field] = sorted(value for value in problem[field] if value)
        problem["count"] = len(problem["reports"])
    return sorted(problems.values(), key=lambda p: -p["count"])


def report(client, app_id, bundle_id, days=14, now=None, root=None):
    """Everything known about the app breaking, as one document (see the module's docstring). `client` None reads
    only the Organizer.

    crashes: one per key, from TestFlight feedback and the Organizer's logs of the last `days` days (each report
    with its `channel` and `source`: feedback or organizer); diagnostics; organizer: {folder, found, refreshed,
    age_days, stale, points}."""
    now = now or dt.datetime.now(dt.timezone.utc)
    start = now - dt.timedelta(days=days)
    out = {"app_id": app_id, "bundle_id": bundle_id, "generated": now.isoformat(timespec="seconds"), "window_days": days}
    logs = []
    if client:
        names, watched, live = builds(client, app_id)
        out.update(latest_build=names.get(watched[0], "") if watched else "", app_store_build=live,
                   diagnostics=diagnostics(client, names, watched))
        logs = feedback(client, app_id, names, start)
    folder = os.path.join(os.path.expanduser(root or ORGANIZER), bundle_id or "", "Crashes")
    found = bool(bundle_id) and os.path.isdir(folder)
    stored = organizer_logs(folder) if found else []
    sent = {entry["incident"] for entry in logs}  # the Organizer lists the crashes testers sent too
    logs += [entry for entry in stored if entry["incident"] not in sent and (entry["crash"]["when"] or start) >= start]
    refreshed = organizer_refreshed(folder) if found else None
    age = (now - dt.datetime.fromisoformat(refreshed.replace("Z", "+00:00"))).days if refreshed else None
    out["crashes"] = problems_from(logs)
    out["organizer"] = {"folder": folder, "found": found, "refreshed": refreshed, "age_days": age,
                        "stale": age is None or age > STALE_DAYS, "points": organizer_points(folder, stored) if found else []}
    return out
