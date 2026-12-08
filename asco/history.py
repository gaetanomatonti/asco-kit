"""Rankings and popularity over time, in data.sqlite. One ranking per app, term, country and day (the
last one read that day wins); one popularity row per term, country, genre and period.

Several asco processes share the file (two Claude sessions on two apps, the daily job): it's in WAL mode, so
reading never waits for a write, and a write waits up to BUSY seconds for another to finish. Callers commit after
each piece they save, never across a network call, so a write holds the file for milliseconds."""
import datetime as dt
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS ranks (
    app_id INTEGER NOT NULL, term TEXT NOT NULL, country TEXT NOT NULL, day TEXT NOT NULL,
    rank INTEGER, depth INTEGER NOT NULL, read_at TEXT NOT NULL,
    PRIMARY KEY (app_id, term, country, day));
CREATE TABLE IF NOT EXISTS listings (
    app_id INTEGER NOT NULL, scope TEXT NOT NULL, name TEXT, subtitle TEXT, keywords TEXT, version TEXT,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    PRIMARY KEY (app_id, scope, first_seen));
CREATE TABLE IF NOT EXISTS sales (
    app_id INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, country TEXT NOT NULL, device TEXT NOT NULL,
    units INTEGER NOT NULL, cancelled INTEGER NOT NULL, read_at TEXT NOT NULL,
    PRIMARY KEY (app_id, day, kind, country, device));
CREATE TABLE IF NOT EXISTS analytics_instances (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, access TEXT NOT NULL, day TEXT, read_at TEXT NOT NULL,
    PRIMARY KEY (app_id, instance_id));
CREATE TABLE IF NOT EXISTS engagement (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, access TEXT NOT NULL, day TEXT NOT NULL, event TEXT NOT NULL,
    page TEXT NOT NULL, source TEXT NOT NULL, engagement TEXT NOT NULL, device TEXT NOT NULL, territory TEXT NOT NULL,
    counts INTEGER NOT NULL, unique_counts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS engagement_day ON engagement (app_id, day);
CREATE TABLE IF NOT EXISTS ratings (
    app_id INTEGER NOT NULL, country TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL, average REAL NOT NULL,
    PRIMARY KEY (app_id, country, day));
CREATE TABLE IF NOT EXISTS reviews (
    app_id INTEGER NOT NULL, review_id TEXT NOT NULL, day TEXT NOT NULL, country TEXT NOT NULL, rating INTEGER,
    title TEXT, body TEXT, version TEXT, read_at TEXT NOT NULL,
    PRIMARY KEY (app_id, review_id));
CREATE TABLE IF NOT EXISTS acquisition (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, report TEXT NOT NULL, day TEXT NOT NULL, event TEXT NOT NULL,
    engagement TEXT NOT NULL, preorder INTEGER NOT NULL, source TEXT NOT NULL, source_info TEXT NOT NULL,
    campaign TEXT NOT NULL, page TEXT NOT NULL, device TEXT NOT NULL, territory TEXT NOT NULL, counts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS acquisition_day ON acquisition (app_id, report, day);
CREATE TABLE IF NOT EXISTS sessions (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, day TEXT NOT NULL, version TEXT NOT NULL, device TEXT NOT NULL,
    source TEXT NOT NULL, download_day TEXT NOT NULL, territory TEXT NOT NULL, sessions INTEGER NOT NULL,
    seconds INTEGER NOT NULL, devices INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_day ON sessions (app_id, day);
CREATE TABLE IF NOT EXISTS installs (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, day TEXT NOT NULL, event TEXT NOT NULL, kind TEXT NOT NULL,
    version TEXT NOT NULL, device TEXT NOT NULL, source TEXT NOT NULL, download_day TEXT NOT NULL,
    territory TEXT NOT NULL, counts INTEGER NOT NULL, devices INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS installs_day ON installs (app_id, day);
CREATE TABLE IF NOT EXISTS demand (
    term TEXT NOT NULL, country TEXT NOT NULL, day TEXT NOT NULL, prefix INTEGER, position INTEGER, estimate INTEGER NOT NULL,
    PRIMARY KEY (term, country, day));
CREATE TABLE IF NOT EXISTS review_responses (
    review_id TEXT PRIMARY KEY, day TEXT NOT NULL, state TEXT NOT NULL, read_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS crash_counts (
    app_id INTEGER NOT NULL, instance_id TEXT NOT NULL, day TEXT NOT NULL, version TEXT NOT NULL, device TEXT NOT NULL,
    system TEXT NOT NULL, crashes INTEGER NOT NULL, devices INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS crash_counts_day ON crash_counts (app_id, day);
CREATE TABLE IF NOT EXISTS app_info (
    app_id INTEGER PRIMARY KEY, primary_locale TEXT, read_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS popularity (
    term TEXT NOT NULL, country TEXT NOT NULL, genre TEXT NOT NULL, granularity TEXT NOT NULL,
    period TEXT NOT NULL, popularity INTEGER, tier INTEGER, rank_in_genre INTEGER, popularity_in_genre INTEGER,
    read_at TEXT NOT NULL,
    PRIMARY KEY (term, country, genre, granularity, period));
"""


OPEN = []
BUSY = 60


def connect(file=None):
    database = sqlite3.connect(file or config.path("data.sqlite"), timeout=BUSY)
    database.row_factory = sqlite3.Row
    database.execute("PRAGMA journal_mode = WAL")  # kept in the file: readers and a writer side by side
    database.executescript(SCHEMA)
    OPEN.append(database)
    return database


def close_all():
    """The CLI closes what a command opened when it ends."""
    while OPEN:
        OPEN.pop().close()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def since(days):
    """The first day of the last `days` days, as an ISO date; every day there is for None."""
    return (dt.date.today() - dt.timedelta(days=days)).isoformat() if days else "0000"


def save_rank(database, app_id, ranking, day=None):
    database.execute("INSERT OR REPLACE INTO ranks VALUES (?, ?, ?, ?, ?, ?, ?)", (
        app_id, ranking["term"].lower(), ranking["country"], day or dt.date.today().isoformat(),
        ranking["rank"], ranking["of"], now()))


def save_popularity(database, row, granularity):
    database.execute("INSERT OR REPLACE INTO popularity VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
        row["searchTerm"], row["countryOrRegion"], row.get("genre", ""), granularity,
        row.get("week") or row.get("month"), row.get("searchPopularity1to100"), row.get("searchPopularity1to5"),
        row.get("rankInGenre"), row.get("searchPopularityInGenre"), now()))


def save_demand(database, term, country, found, estimate, day=None):
    """The App Store's autocomplete reach for a term (asco/hints.py), never mixed with Apple's popularity."""
    database.execute("INSERT OR REPLACE INTO demand VALUES (?, ?, ?, ?, ?, ?)", (
        term.lower(), country.upper(), day or dt.date.today().isoformat(), (found or {}).get("prefix"),
        (found or {}).get("position"), estimate))


def demand(database, country=None):
    """The latest demand estimate per (term, country): {(term, country): {day, prefix, position, estimate}}."""
    rows = database.execute(
        "SELECT term, country, day, prefix, position, estimate FROM demand "
        "JOIN (SELECT term, country, MAX(day) AS day FROM demand GROUP BY term, country) USING (term, country, day) "
        "WHERE :country IS NULL OR country = :country", {"country": country.upper() if country else None})
    return {(row["term"], row["country"]): dict(row) for row in rows}


LISTING_FIELDS = ("name", "subtitle", "keywords", "version")


def save_listing(database, app_id, scope, fields, day=None):
    """Keeps a listing only when it changes: the same texts as the latest snapshot just move its
    last_seen. `scope` is a locale from App Store Connect ("it", "en-US") or "store:<country>" for what the
    public App Store shows (name and version only, the way competitors are seen). Returns True for a new
    snapshot."""
    day = day or dt.date.today().isoformat()
    values = tuple(fields.get(field) for field in LISTING_FIELDS)
    latest = database.execute("SELECT * FROM listings WHERE app_id = ? AND scope = ? ORDER BY first_seen DESC LIMIT 1",
                              (app_id, scope)).fetchone()
    if latest and tuple(latest[field] for field in LISTING_FIELDS) == values:
        database.execute("UPDATE listings SET last_seen = ? WHERE app_id = ? AND scope = ? AND first_seen = ?",
                         (max(day, latest["last_seen"]), app_id, scope, latest["first_seen"]))
        return False
    database.execute("INSERT OR REPLACE INTO listings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (app_id, scope, *values, day, day))
    return True


def save_primary_locale(database, app_id, locale):
    database.execute("INSERT OR REPLACE INTO app_info VALUES (?, ?, ?)", (app_id, locale, now()))


def primary_locale(database, app_id):
    """The app's primary language as App Store Connect last said, or None."""
    row = database.execute("SELECT primary_locale FROM app_info WHERE app_id = ?", (app_id,)).fetchone()
    return row["primary_locale"] if row else None


def filled(database, app_id):
    """The locales the app's listing has, as App Store Connect last showed them ({locale: latest snapshot}): one
    removed since isn't seen on the latest read, and isn't filled any more."""
    latest = {}
    for row in listings(database, app_id):
        if not row["scope"].startswith("store:") and row["last_seen"] >= latest.get(row["scope"], {}).get("last_seen", ""):
            latest[row["scope"]] = row
    last_read = max((row["last_seen"] for row in latest.values()), default=None)
    return {locale: row for locale, row in latest.items() if row["last_seen"] == last_read}


def listings(database, app_id, scope=None):
    sql, args = "SELECT * FROM listings WHERE app_id = ?", [app_id]
    if scope:
        sql, args = sql + " AND scope = ?", args + [scope]
    return [dict(row) for row in database.execute(sql + " ORDER BY scope, first_seen", args)]


def save_sales(database, app_id, rows, days):
    """A day's rows replace what was stored for it: Apple's report for a day is final once published, and
    a day read again (the last few, every morning) must not count twice."""
    for day in days:
        database.execute("DELETE FROM sales WHERE app_id = ? AND day = ?", (app_id, day))
    for row in rows:
        database.execute(
            "INSERT INTO sales VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "units = units + excluded.units, cancelled = cancelled + excluded.cancelled",
            (app_id, row["day"], row["kind"], row["country"] or "", row["device"] or "", row["units"],
             row["cancelled"], now()))


def sales(database, app_id, days=None):
    sql, args = "SELECT day, kind, country, device, units, cancelled FROM sales WHERE app_id = ?", [app_id]
    if days:
        sql, args = sql + " AND day >= ?", args + [since(days)]
    return [dict(row) for row in database.execute(sql + " ORDER BY day, kind, country, device", args)]


def save_ratings(database, app_id, row, day=None):
    database.execute("INSERT OR REPLACE INTO ratings VALUES (?, ?, ?, ?, ?)",
                     (app_id, row["country"], day or dt.date.today().isoformat(), row["count"], row["average"]))


def save_reviews(database, app_id, rows):
    """New reviews only (a review keeps its id); returns how many were new."""
    before = database.total_changes
    for row in rows:
        database.execute("INSERT OR IGNORE INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            app_id, row["id"], row["day"], row["country"], row["rating"], row["title"], row["body"],
            row["version"], now()))
    new = database.total_changes - before
    # The app's answers, kept current (one can be written, replaced or published later): not counted as new reviews.
    for row in rows:
        if row.get("response"):
            save_response(database, row["id"], row["response"]["day"], row["response"]["state"])
    return new


def save_response(database, review_id, day, state):
    database.execute("INSERT OR REPLACE INTO review_responses VALUES (?, ?, ?, ?)", (review_id, day, state, now()))


def ratings_history(database, app_ids, days=None):
    start = since(days)
    marks = ",".join("?" * len(app_ids))
    return [dict(row) for row in database.execute(
        f"SELECT app_id, country, day, count, average FROM ratings WHERE app_id IN ({marks}) AND day >= ? "
        "ORDER BY day, country, app_id", [*app_ids, start])]


def reviews_list(database, app_ids, days=None, country=None):
    start = since(days)
    marks = ",".join("?" * len(app_ids))
    sql = (f"SELECT app_id, reviews.review_id, reviews.day, country, rating, title, body, version, "
           f"review_responses.state AS answered FROM reviews LEFT JOIN review_responses USING (review_id) "
           f"WHERE app_id IN ({marks}) AND reviews.day >= ?")
    args = [*app_ids, start]
    if country:
        sql, args = sql + " AND country = ?", args + [country.upper()]
    return [dict(row) for row in database.execute(sql + " ORDER BY reviews.day DESC, app_id", args)]


def instance_read(database, app_id, instance_id):
    return database.execute("SELECT 1 FROM analytics_instances WHERE app_id = ? AND instance_id = ?",
                            (app_id, instance_id)).fetchone() is not None


def save_instance(database, app_id, instance, access, rows):
    """An Analytics report instance's rows, once. Instances overlap: each restates the last few days in full,
    corrected (seen on 2026-10-22: Oct 20 identical in three), so engagement() reads each day from the
    latest instance that has it, never a sum."""
    for row in rows:
        database.execute("INSERT INTO engagement VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            app_id, instance["id"], access, row["day"], row["event"], row["page"], row["source"], row["engagement"],
            row["device"], row["territory"], row["counts"], row["unique"]))
    database.execute("INSERT INTO analytics_instances VALUES (?, ?, ?, ?, ?)",
                     (app_id, instance["id"], access, instance.get("day"), now()))


def save_acquisition(database, app_id, instance, access, report, rows):
    """A downloads or detailed report instance's rows, once (like save_instance: read back per day from the
    latest instance, never summed)."""
    for row in rows:
        database.execute("INSERT INTO acquisition VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            app_id, instance["id"], report, row["day"], row["event"], row["engagement"], int(row["preorder"]),
            row["source"], row["source_info"], row["campaign"], row["page"], row["device"], row["territory"],
            row["counts"]))
    database.execute("INSERT INTO analytics_instances VALUES (?, ?, ?, ?, ?)",
                     (app_id, instance["id"], access, instance.get("day"), now()))


def save_crash_counts(database, app_id, instance, access, rows):
    """An App Crashes report instance's rows, once (read back per day from the latest instance, never summed)."""
    for row in rows:
        database.execute("INSERT INTO crash_counts VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            app_id, instance["id"], row["day"], row["version"], row["device"], row["system"], row["crashes"], row["devices"]))
    database.execute("INSERT INTO analytics_instances VALUES (?, ?, ?, ?, ?)",
                     (app_id, instance["id"], access, instance.get("day"), now()))


def save_usage(database, app_id, instance, access, report, rows):
    """An App Sessions ("sessions") or Installation and Deletion ("installs") report instance's rows, once (read
    back per day from the latest instance, never summed)."""
    for row in rows:
        if report == "sessions":
            database.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                app_id, instance["id"], row["day"], row["version"], row["device"], row["source"], row["download_day"],
                row["territory"], row["sessions"], row["seconds"], row["devices"]))
        else:
            database.execute("INSERT INTO installs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                app_id, instance["id"], row["day"], row["event"], row["kind"], row["version"], row["device"],
                row["source"], row["download_day"], row["territory"], row["counts"], row["devices"]))
    database.execute("INSERT INTO analytics_instances VALUES (?, ?, ?, ?, ?)",
                     (app_id, instance["id"], access, instance.get("day"), now()))


USAGE_GROUPS = ("source", "territory", "device", "version")
# How long after the download a session happened, in days: the day itself, the first week, and so on.
AGES = (("day 0", 0, 0), ("days 1-6", 1, 6), ("days 7-29", 7, 29), ("day 30+", 30, 100000))


def latest(table):
    """SQL: for each day of `table`, the report instance to read it from (the latest; instances restate days)."""
    return f"""
        WITH ranked AS (
            SELECT t.day, t.instance_id,
                   ROW_NUMBER() OVER (PARTITION BY t.day ORDER BY i.day DESC, i.access = 'ONGOING' DESC,
                                      i.read_at DESC) AS position
            FROM (SELECT DISTINCT day, instance_id FROM {table} WHERE app_id = :app) t
            JOIN analytics_instances i ON i.app_id = :app AND i.instance_id = t.instance_id)"""


def usage(database, app_id, days=None, by=None):
    """Per day (and per `by`): devices that opened the app, sessions and their seconds, devices that installed it
    for the first time or again, and devices that deleted it. A device counts once per row of Apple's report
    (version, source, download day, territory): on one day that is one device, across days the same device counts
    again, so sum sessions over days, never devices."""
    if by is not None and by not in USAGE_GROUPS:
        raise ValueError(f"by is one of {', '.join(USAGE_GROUPS)}")
    group, args = (f", t.{by}" if by else ""), {"app": app_id, "since": since(days)}
    opened = database.execute(f"""{latest("sessions")}
        SELECT t.day{group}, SUM(t.devices) AS active_devices, SUM(t.sessions) AS sessions, SUM(t.seconds) AS seconds
        FROM sessions t JOIN ranked r ON r.day = t.day AND r.instance_id = t.instance_id AND r.position = 1
        WHERE t.app_id = :app AND t.day >= :since GROUP BY t.day{group}""", args).fetchall()
    changed = database.execute(f"""{latest("installs")}
        SELECT t.day{group},
               SUM(CASE WHEN t.event = 'Install' AND t.kind IN ('First-time download', 'Redownload') THEN t.devices
                        ELSE 0 END) AS installs,
               SUM(CASE WHEN t.event = 'Delete' THEN t.devices ELSE 0 END) AS deletions
        FROM installs t JOIN ranked r ON r.day = t.day AND r.instance_id = t.instance_id AND r.position = 1
        WHERE t.app_id = :app AND t.day >= :since GROUP BY t.day{group}""", args).fetchall()
    empty = {"active_devices": 0, "sessions": 0, "seconds": 0, "installs": 0, "deletions": 0}
    out = {}
    for row in [*opened, *changed]:
        row = dict(row)
        key = (row["day"], row.get(by) if by else None)
        out.setdefault(key, {"day": row["day"], **({by: row[by]} if by else {}), **empty}).update(
            {name: value for name, value in row.items() if name in empty})
    return [out[key] for key in sorted(out, key=lambda k: (k[0], k[1] or ""))]


def retention(database, app_id, days=None, by=None):
    """Per age of the install (and per `by`): how many device-days of use and sessions happened that long after
    the download. A device-day is one device on one day: ten of them at "days 7-29" are ten visits by people who
    had the app for at least a week, whoever they were. Sessions with no download day (a device that got the app
    before the reports began, or another way) are under "unknown"."""
    if by is not None and by not in USAGE_GROUPS:
        raise ValueError(f"by is one of {', '.join(USAGE_GROUPS)}")
    group = f", t.{by}" if by else ""
    cases = " ".join(f"WHEN julianday(t.day) - julianday(t.download_day) BETWEEN {low} AND {high} THEN '{name}'"
                     for name, low, high in AGES)
    rows = database.execute(f"""{latest("sessions")}
        SELECT CASE WHEN t.download_day = '' THEN 'unknown' {cases} ELSE 'unknown' END AS age{group},
               SUM(t.devices) AS device_days, SUM(t.sessions) AS sessions, SUM(t.seconds) AS seconds
        FROM sessions t JOIN ranked r ON r.day = t.day AND r.instance_id = t.instance_id AND r.position = 1
        WHERE t.app_id = :app AND t.day >= :since GROUP BY age{group}""", {"app": app_id, "since": since(days)}).fetchall()
    order = {name: index for index, (name, _, _) in enumerate(AGES)}
    return sorted((dict(row) for row in rows), key=lambda row: ((row.get(by) or "") if by else "", order.get(row["age"], 99)))


def crash_counts(database, app_id, days=None):
    """App Store crashes per day and version, each day from its latest report instance: crashes, and devices (summed
    over device kinds and systems: a person on two devices counts twice)."""
    sql = """
        WITH ranked AS (
            SELECT c.day, c.instance_id,
                   ROW_NUMBER() OVER (PARTITION BY c.day ORDER BY i.day DESC, i.access = 'ONGOING' DESC,
                                      i.read_at DESC) AS position
            FROM (SELECT DISTINCT day, instance_id FROM crash_counts WHERE app_id = :app) c
            JOIN analytics_instances i ON i.app_id = :app AND i.instance_id = c.instance_id)
        SELECT c.day, c.version, SUM(c.crashes) AS crashes, SUM(c.devices) AS devices
        FROM crash_counts c JOIN ranked r ON r.day = c.day AND r.instance_id = c.instance_id AND r.position = 1
        WHERE c.app_id = :app AND c.day >= :since
        GROUP BY c.day, c.version ORDER BY c.day, c.version"""
    return [dict(row) for row in database.execute(sql, {"app": app_id, "since": since(days)})]


ACQUISITION_GROUPS = ("source", "source_info", "campaign", "territory", "device")


def acquisition(database, app_id, report, days=None, by=None):
    """Per day (and per `by`) from one of the ACQUISITION reports, each day from its latest instance:
    downloads: new (first-time, not fulfilling a pre-order), preorders (pre-orders fulfilled at release),
    redownloads, restores; engagement_detailed: impressions, page_views, get_taps."""
    if by is not None and by not in ACQUISITION_GROUPS:
        raise ValueError(f"by is one of {', '.join(ACQUISITION_GROUPS)}")
    group = f", a.{by}" if by else ""
    start = since(days)
    if report.startswith("downloads"):
        sums = """SUM(CASE WHEN a.event = 'First-time download' AND a.preorder = 0 THEN a.counts ELSE 0 END) AS new,
               SUM(CASE WHEN a.event = 'First-time download' AND a.preorder = 1 THEN a.counts ELSE 0 END) AS preorders,
               SUM(CASE WHEN a.event = 'Redownload' THEN a.counts ELSE 0 END) AS redownloads,
               SUM(CASE WHEN a.event = 'Restore' THEN a.counts ELSE 0 END) AS restores"""
    else:
        sums = """SUM(CASE WHEN a.event = 'Impression' THEN a.counts ELSE 0 END) AS impressions,
               SUM(CASE WHEN a.event = 'Page view' THEN a.counts ELSE 0 END) AS page_views,
               SUM(CASE WHEN a.event = 'Tap' AND a.engagement = 'Get' THEN a.counts ELSE 0 END) AS get_taps"""
    sql = f"""
        WITH ranked AS (
            SELECT a.day, a.instance_id,
                   ROW_NUMBER() OVER (PARTITION BY a.day ORDER BY i.day DESC, i.access = 'ONGOING' DESC,
                                      i.read_at DESC) AS position
            FROM (SELECT DISTINCT day, instance_id FROM acquisition WHERE app_id = :app AND report = :report) a
            JOIN analytics_instances i ON i.app_id = :app AND i.instance_id = a.instance_id)
        SELECT a.day{group}, {sums}
        FROM acquisition a JOIN ranked r ON r.day = a.day AND r.instance_id = a.instance_id AND r.position = 1
        WHERE a.app_id = :app AND a.report = :report AND a.day >= :since
        GROUP BY a.day{group} ORDER BY a.day{group}"""
    return [dict(row) for row in database.execute(sql, {"app": app_id, "report": report, "since": start})]


def engagement(database, app_id, days=None, by=None):
    """Per day (and per `by`: territory, source, device, page): impressions, product page views and Get taps.
    Each day comes from the latest instance that has it (by processing date, the ongoing request winning a tie
    with the snapshot): instances restate days, they don't add to them."""
    group = f", e.{by}" if by in ("territory", "source", "device", "page") else ""
    start = since(days)
    sql = f"""
        WITH ranked AS (
            SELECT e.day, e.instance_id,
                   ROW_NUMBER() OVER (PARTITION BY e.day ORDER BY i.day DESC, i.access = 'ONGOING' DESC,
                                      i.read_at DESC) AS position
            FROM (SELECT DISTINCT day, instance_id FROM engagement WHERE app_id = :app) e
            JOIN analytics_instances i ON i.app_id = :app AND i.instance_id = e.instance_id)
        SELECT e.day{group},
               SUM(CASE WHEN e.event = 'Impression' THEN e.counts ELSE 0 END) AS impressions,
               SUM(CASE WHEN e.event = 'Page view' THEN e.counts ELSE 0 END) AS page_views,
               SUM(CASE WHEN e.event = 'Tap' AND e.engagement = 'Get' THEN e.counts ELSE 0 END) AS get_taps
        FROM engagement e JOIN ranked r ON r.day = e.day AND r.instance_id = e.instance_id AND r.position = 1
        WHERE e.app_id = :app AND e.day >= :since
        GROUP BY e.day{group} ORDER BY e.day{group}"""
    return [dict(row) for row in database.execute(sql, {"app": app_id, "since": start})]


def ranks(database, app_id, term=None, country=None, days=30):
    sql = "SELECT term, country, day, rank, depth FROM ranks WHERE app_id = ? AND day >= ?"
    args = [app_id, since(days)]
    if term:
        sql, args = sql + " AND term = ?", args + [term.lower()]
    if country:
        sql, args = sql + " AND country = ?", args + [country.upper()]
    return [dict(row) for row in database.execute(sql + " ORDER BY term, country, day", args)]


def popularity(database, terms=None, country=None):
    sql, args = "SELECT * FROM popularity WHERE 1", []
    if terms is not None:  # [] is no term, not every one
        sql += f" AND term IN ({','.join('?' * len(terms))})"
        args += [term.lower() for term in terms]
    if country:
        sql, args = sql + " AND country = ?", args + [country.upper()]
    return [dict(row) for row in database.execute(sql + " ORDER BY term, country, period", args)]
