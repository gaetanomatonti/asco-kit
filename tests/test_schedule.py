import os
import plistlib
import subprocess
import unittest
from unittest import mock

from asco import schedule
from support import Home


class Launchd(Home):
    def setUp(self):
        super().setUp()
        self.plist = os.path.join(self.home, "LaunchAgents", f"{schedule.LABEL}.plist")
        self.enterContext(mock.patch.object(schedule, "plist_path", lambda: self.plist))
        self.calls = []

    def run_launchctl(self, command, **kwargs):
        self.calls.append(command[1:])
        loaded = os.path.exists(self.plist)
        if command[1] == "print":
            return subprocess.CompletedProcess(command, 0 if loaded else 113, "\tlast exit code = 0\n", "")
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_the_job_runs_track_with_absolute_paths(self):
        job = schedule.job(9, 30, python="/py/python3.13", asco="/repo/bin/asco")
        self.assertEqual(job["ProgramArguments"], ["/py/python3.13", "/repo/bin/asco", "track", "--all"])
        self.assertEqual(job["StartCalendarInterval"], {"Hour": 9, "Minute": 30})
        self.assertEqual(job["EnvironmentVariables"]["ASCO_HOME"], self.home)
        self.assertEqual(job["StandardOutPath"], os.path.join(self.home, "logs", "track.log"))
        # The Python that runs it is a real one, not pyenv's shim (launchd has no shell to resolve it).
        self.assertNotIn("shims", schedule.job(9, 30)["ProgramArguments"][0])

    def test_install_replaces_a_previous_job_then_remove_clears_it(self):
        schedule.install(7, 5, run=self.run_launchctl)
        uid = os.getuid()
        self.assertEqual(self.calls, [["bootout", f"gui/{uid}/{schedule.LABEL}"],
                                      ["bootstrap", f"gui/{uid}", self.plist]])
        with open(self.plist, "rb") as file:
            self.assertEqual(plistlib.load(file)["StartCalendarInterval"], {"Hour": 7, "Minute": 5})
        state = schedule.status(run=self.run_launchctl)
        self.assertEqual((state["installed"], state["at"], state["lastExit"]), (True, "07:05", "0"))
        schedule.remove(run=self.run_launchctl)
        self.assertFalse(os.path.exists(self.plist))
        self.assertEqual(schedule.status(run=self.run_launchctl), {"installed": False})

    def test_a_failed_bootstrap_is_reported(self):
        failing = lambda command, **kw: subprocess.CompletedProcess(command, 5, "", "Input/output error")
        with self.assertRaisesRegex(RuntimeError, "bootstrap failed: Input/output error"):
            schedule.install(9, 30, run=failing)


if __name__ == "__main__":
    unittest.main()
