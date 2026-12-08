#!/usr/bin/env python3
"""Checks how the page reads the way a server's last run ended (#48), and "still starting" time, from systemd's
fields. No systemd needed: the fields are written out here. Touches nothing.

Safe to run anywhere:  python3 -I tests/safe/how-it-ended.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
os.environ["MCS_HOME"] = tempfile.mkdtemp()  # before the import: the tools read the data folder once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsweb as w  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def ended(state, code, status):
    return w.how_it_ended({"ActiveState": state, "ExecMainCode": code, "ExecMainStatus": status})


check("exit 0 is clean", ended("inactive", "1", "0") == "clean")
check("exit 1 is an error code", ended("inactive", "1", "1") == "exit:1")
check("exit 143 (Java after SIGTERM) is a forced stop", ended("inactive", "1", "143") == "signal:TERM")
check("exit 137 (after SIGKILL) is a forced stop", ended("failed", "1", "137") == "signal:KILL")
check("killed by TERM", ended("inactive", "2", "15") == "signal:TERM")
check("killed by KILL", ended("failed", "2", "9") == "signal:KILL")
check("core dump", ended("failed", "3", "6") == "signal:ABRT")
check("still running: nothing", ended("active", "0", "0") == "")
check("never ran: nothing", ended("inactive", "0", "0") == "")
check("fields missing: nothing", w.how_it_ended({"ActiveState": "inactive"}) == "")
check("odd text: nothing", ended("inactive", "x", "0") == "")

now_us = int(time.monotonic() * 1e6)
ago_us = min(180_000_000, now_us - 1_000_000)  # 3 minutes, or less on a machine (a CI runner) that booted moments ago
got = w.starting_for({"ActiveState": "activating", "InactiveExitTimestampMonotonic": str(now_us - ago_us)})
check("starting time counted from systemd's clock", got is not None and abs(got - ago_us // 1_000_000) <= 2)
check("running: not starting", w.starting_for({"ActiveState": "active", "InactiveExitTimestampMonotonic": str(now_us)}) is None)
check("no time: not starting", w.starting_for({"ActiveState": "activating", "InactiveExitTimestampMonotonic": "0"}) is None)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
