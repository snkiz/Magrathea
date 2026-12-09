#!/usr/bin/env python3
"""Checks how the page reads the way a server's last run ended (#48), and "still starting" time, from systemd's
fields and the .mcs-ended file. No systemd needed: the fields are written out here. Touches only a temporary folder.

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

### The .mcs-ended line MCS-ended writes (systemd forgets a normally stopped server's fields once it unloads the unit)
d = Path(tempfile.mkdtemp())
RUN, OLD = "a" * 32, "b" * 32
(d / ".mcs-runs").write_text(f"{OLD} 1700000000\n{RUN} 1700000100\n")
gone = {"ActiveState": "inactive"}  # what systemctl show gives for an unloaded unit: no ExecMain fields


def from_file(line, st=gone):
    (d / ".mcs-ended").write_text(line + "\n")
    return w.how_it_ended(st, d)


check("file: exited 0 is clean", from_file(f"{RUN} success exited 0") == "clean")
check("file: exited 143 is a forced stop", from_file(f"{RUN} success exited 143") == "signal:TERM")
check("file: exited 1 is an error code", from_file(f"{RUN} exit-code exited 1") == "exit:1")
check("file: killed by name", from_file(f"{RUN} signal killed KILL") == "signal:KILL")
check("file: killed by number", from_file(f"{RUN} signal killed 9") == "signal:KILL")
check("file: core dump", from_file(f"{RUN} core-dump dumped ABRT") == "signal:ABRT")
check("file: an older run's line is not used", from_file(f"{OLD} success exited 0") == "")
check("file: an unknown signal name is not used", from_file(f"{RUN} signal killed NOPE") == "")
check("file: odd text is not used", from_file("garbage") == "")
check("file: still running wins", from_file(f"{RUN} success exited 0", {"ActiveState": "active"}) == "")
check("file: no line for this run, systemd's fields are used",
      from_file(f"{OLD} success exited 0", {"ActiveState": "failed", "ExecMainCode": "2", "ExecMainStatus": "9"}) == "signal:KILL")
up = {"ActiveState": "active", "NRestarts": "0"}
check("crash before this run counts as a restart when systemd says 0", from_file(f"{OLD} exit-code exited 137") == "" and w.restarts_of(d, up) == 1)
check("a clean end before this run is no restart", from_file(f"{OLD} success exited 0") == "" and w.restarts_of(d, up) == 0)
check("systemd's own count wins when it has one", w.restarts_of(d, {"ActiveState": "active", "NRestarts": "3"}) == 3)
from_file(f"{OLD} signal killed KILL")
check("stopped: no restarts shown", w.restarts_of(d, {"ActiveState": "inactive", "NRestarts": "0"}) == 0)
check("the newest run's own end is not 'the run before'", from_file(f"{RUN} exit-code exited 1", up) == "" and w.restarts_of(d, up) == 0)
(d / ".mcs-ended").unlink()
check("no file: systemd's fields", w.how_it_ended({"ActiveState": "inactive", "ExecMainCode": "1", "ExecMainStatus": "0"}, d) == "clean")

now_us = int(time.monotonic() * 1e6)
ago_us = min(180_000_000, now_us - 1_000_000)  # 3 minutes, or less on a machine (a CI runner) that booted moments ago
got = w.starting_for({"ActiveState": "activating", "InactiveExitTimestampMonotonic": str(now_us - ago_us)})
check("starting time counted from systemd's clock", got is not None and abs(got - ago_us // 1_000_000) <= 2)
check("running: not starting", w.starting_for({"ActiveState": "active", "InactiveExitTimestampMonotonic": str(now_us)}) is None)
check("no time: not starting", w.starting_for({"ActiveState": "activating", "InactiveExitTimestampMonotonic": "0"}) is None)

### #96: a restart after a crash, and hangs in the notices
hours_us = min(3 * 3600 * 1_000_000, now_us - 1_000_000)
got = w.starting_for({"ActiveState": "activating", "SubState": "start", "InactiveExitTimestampMonotonic": str(now_us - hours_us),
                      "ExecMainStartTimestampMonotonic": str(now_us - 5_000_000)})
check("starting time is this run's, not the first start's hours ago", got is not None and got <= 7)
check("waiting to restart after a crash: not starting",
      w.starting_for({"ActiveState": "activating", "SubState": "auto-restart", "ExecMainStartTimestampMonotonic": str(now_us)}) is None)
stuck = {"ActiveState": "activating", "SubState": "start", "ExecMainStartTimestampMonotonic": str(now_us - ago_us)}
long_enough = ago_us >= w.STUCK_AFTER * 1_000_000
n = w.start_notices({"slow": stuck})
check("a server starting for over 2 minutes gets a notice", not long_enough or (len(n) == 1 and n[0]["id"].startswith("stuck:slow")))
n = w.start_notices({"hung": {"ActiveState": "failed", "Result": "timeout"}})
check("a start that timed out gets a notice that says so",
      len(n) == 1 and n[0]["level"] == "bad" and "did not finish starting" in n[0]["text"])
check("a plain crash is not called a hang", w.start_notices({"c": {"ActiveState": "failed", "Result": "exit-code"}}) == [])
check("a running server gets no start notice", w.start_notices({"r": {"ActiveState": "active", "Result": "success"}}) == [])

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
