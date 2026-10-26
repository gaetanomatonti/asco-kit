"""Two asco processes at once (two Claude sessions on two apps, the daily job): the history and apps.toml."""
import os
import subprocess
import sys
import time
import tomllib

from asco import history
from support import Home

ASCO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "asco")


class History(Home):
    def test_reads_never_wait_and_a_write_waits_for_the_other(self):
        # Another process (another session, the daily job) writes, and holds its write for a second.
        holder = subprocess.Popen([sys.executable, "-c", (
            "import sys, time; sys.path.insert(0, sys.argv[1]); from asco import history\n"
            "database = history.connect()\n"
            "history.save_rank(database, 1, {'term': 'cucina', 'country': 'IT', 'rank': 4, 'of': 200}, '2026-10-26')\n"
            "print('writing', flush=True); time.sleep(1); database.commit()"), os.path.dirname(ASCO) + "/.."],
            env={**os.environ, "ASCO_HOME": self.home}, stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "writing")
        database = history.connect()
        # What isn't committed isn't seen, and reading doesn't wait for it.
        started = time.monotonic()
        self.assertEqual(history.ranks(database, 1, days=None), [])
        self.assertLess(time.monotonic() - started, 0.5)
        # A write waits for the other one, then goes through.
        history.save_rank(database, 2, {"term": "cucina", "country": "IT", "rank": 9, "of": 200}, "2026-10-26")
        database.commit()
        self.assertEqual(holder.wait(), 0)
        self.assertEqual([r["rank"] for r in history.ranks(database, 1, days=None)], [4])


class Settings(Home):
    def test_two_sessions_adding_keywords_at_once_both_keep_theirs(self):
        self.write("apps.toml", '[one]\nid = 1\ncountries = ["IT"]\n\n[two]\nid = 2\ncountries = ["US"]\n')
        environment = {**os.environ, "ASCO_HOME": self.home}
        runs = [subprocess.Popen([sys.executable, ASCO, "keywords", "add", app, f"{app}-{n}"], env=environment,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                for n in range(8) for app in ("one", "two")]
        for run in runs:
            self.assertEqual(run.wait(), 0, run.stderr.read())
            run.stderr.close()
        with open(os.path.join(self.home, "apps.toml"), "rb") as file:
            table = tomllib.load(file)
        self.assertEqual(sorted(table["one"]["keywords"]), [f"one-{n}" for n in range(8)])
        self.assertEqual(sorted(table["two"]["keywords"]), [f"two-{n}" for n in range(8)])
