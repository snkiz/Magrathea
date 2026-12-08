#!/usr/bin/env python3
"""Checks the console's runs (#101) and the tick-rate answer (#64) without systemd: reading .mcs-runs, keeping only
journal lines from the server's own unit, and reading the server's tick reply. Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/console-runs.py
"""
import json
import os
import sys
import tempfile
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


A, B = "a" * 32, "0123456789abcdef" * 2
d = Path(tempfile.mkdtemp())
check("no file: no runs", w.runs(d) == [])
(d / ".mcs-runs").write_text(f"{A} 100\n{B} 200\n")
check("two runs, oldest first", w.runs(d) == [(A, 100), (B, 200)])
(d / ".mcs-runs").write_text(f"junk\n{A.upper()} 1\n{A} x\n../../etc 5\n{A} 100\n{B} 200 extra\n{B} 300\n")
check("odd lines are skipped", w.runs(d) == [(A, 100), (B, 300)])
(d / ".mcs-runs").write_text("".join(f"{c * 32} {i}\n" for i, c in enumerate("abcdef")))
check("only the last two are kept", [r[1] for r in w.runs(d)] == [4, 5])

args = w.journal_args("s1", A)
check("one run: both id fields asked for", f"_SYSTEMD_INVOCATION_ID={A}" in args and f"INVOCATION_ID={A}" in args)
check("no run known: the whole unit, as before", w.journal_args("s1", None)[:2] == ["-u", "MCS@s1.service"])


def line(msg, unit="MCS@s1.service", field="_SYSTEMD_UNIT"):
    return json.dumps({"MESSAGE": msg, field: unit}).encode()


check("the server's own line is kept", w.journal_text(line("hello"), "s1") == "hello")
check("systemd's line about the unit is kept", w.journal_text(line("Started", field="UNIT"), "s1") == "Started")
check("another unit's line is dropped (a planted run id shows nothing)", w.journal_text(line("secret", "sshd.service"), "s1") is None)
check("another server's line is dropped", w.journal_text(line("hi", "MCS@s2.service"), "s1") is None)
check("text that isn't UTF-8 comes as bytes and is read",
      w.journal_text(json.dumps({"MESSAGE": [104, 105, 255], "_SYSTEMD_UNIT": "MCS@s1.service"}).encode(), "s1") == "hi�")
check("not JSON: dropped", w.journal_text(b"plain text", "s1") is None)

check("Paper: tps", w.tick_command({"type": "paper", "mc": "1.21.4"}) == "tps")
check("vanilla 1.20.3: tick query", w.tick_command({"type": "vanilla", "mc": "1.20.3"}) == "tick query")
check("fabric 26.1: tick query", w.tick_command({"type": "fabric", "mc": "26.1"}) == "tick query")
check("vanilla 1.20.2: none", w.tick_command({"type": "vanilla", "mc": "1.20.2"}) is None)
check("not recorded: none", w.tick_command({}) is None)
check("vanilla reply", w.tick_answer(["[12:00:00] [Server thread/INFO]: Target tick rate: 20.0 per second.",
                                      "[12:00:00] [Server thread/INFO]: Average time per tick: 3.2ms (Target: 50.0ms)"]) == "20.0 TPS · 3.2 ms")
check("vanilla reply, slow server", w.tick_answer(["Average time per tick: 80.0ms (Target: 50.0ms)"]) == "12.5 TPS · 80.0 ms")
check("Paper reply", w.tick_answer(["[12:00:00 INFO]: TPS from last 1m, 5m, 15m: *20.0, 19.98, 19.97"]) == "20.0 TPS")
check("no reply yet", w.tick_answer(["[12:00:00] [Server thread/INFO]: Done (3.1s)!"]) is None)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
