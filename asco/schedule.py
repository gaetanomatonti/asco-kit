"""The daily `asco track --all`, as a launchd job of the person's: no Claude session, no model, just the CLI.

launchd runs a job missed while the Mac slept as soon as it wakes. The keys work without anyone there:
the Secure Enclave key once the Mac has been unlocked after starting, the keychain key while the
person is logged in. Output goes to logs/track.log in ASCO_HOME.
"""
import os
import plistlib
import subprocess
import sys

from . import config

LABEL = "local.asco-kit.track"


def plist_path():
    return os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


def log_path():
    return config.path("logs", "track.log")


def job(hour, minute, python=None, asco=None):
    """The launchd job. Absolute paths throughout: launchd starts with a bare PATH, and the Python that
    runs asco must be 3.11+ (pyenv's shim resolves to it only inside a shell)."""
    python = python or os.path.realpath(sys.executable)
    asco = asco or os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "asco")
    return {
        "Label": LABEL,
        "ProgramArguments": [python, asco, "track", "--all"],
        "EnvironmentVariables": {"ASCO_HOME": config.home(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": log_path(),
        "StandardErrorPath": log_path(),
        "ProcessType": "Background",
        "LowPriorityIO": True,
    }


def launchctl(*arguments, run=subprocess.run):
    return run(["launchctl", *arguments], capture_output=True, text=True)


def install(hour, minute, run=subprocess.run):
    os.makedirs(os.path.dirname(log_path()), mode=0o700, exist_ok=True)
    os.makedirs(os.path.dirname(plist_path()), exist_ok=True)
    domain = f"gui/{os.getuid()}"
    launchctl("bootout", f"{domain}/{LABEL}", run=run)  # a previous version, if any
    with open(plist_path(), "wb") as file:
        plistlib.dump(job(hour, minute), file)
    done = launchctl("bootstrap", domain, plist_path(), run=run)
    if done.returncode:
        raise RuntimeError(f"launchctl bootstrap failed: {done.stderr.strip()}")


def remove(run=subprocess.run):
    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", run=run)
    if os.path.exists(plist_path()):
        os.remove(plist_path())


def status(run=subprocess.run):
    """{"installed", "at", "lastExit", "log"}: what launchd knows and the log's last lines."""
    if not os.path.exists(plist_path()):
        return {"installed": False}
    with open(plist_path(), "rb") as file:
        settings = plistlib.load(file)
    printed = launchctl("print", f"gui/{os.getuid()}/{LABEL}", run=run)
    last_exit = next((line.split("=", 1)[1].strip() for line in printed.stdout.splitlines()
                      if line.strip().startswith("last exit code")), None)
    tail = []
    if os.path.exists(log_path()):
        with open(log_path()) as file:
            tail = file.read().splitlines()[-5:]
    at = settings["StartCalendarInterval"]
    return {"installed": True, "loaded": printed.returncode == 0, "at": f"{at['Hour']:02d}:{at['Minute']:02d}",
            "lastExit": last_exit, "log": log_path(), "logTail": tail}
