#!/usr/bin/env python3
"""Checks backup names with a time zone (#19): new names carry it, old names without one are still read, and the
newest-first order and the weekly pick follow the time in the name. Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/backup-names.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
HOME = Path(tempfile.mkdtemp())
os.environ["MCS_HOME"] = str(HOME)  # before the import: the tools read the data folder once
os.environ["TZ"] = "America/Edmonton"  # a zone with summer time, so the checks mean the same everywhere
time.tzset()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsbackup as mb  # noqa: E402
import mcsoffbox as mo  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


winter = time.mktime((2026, 1, 15, 4, 0, 0, 0, 0, -1))
summer = time.mktime((2026, 7, 15, 4, 0, 0, 0, 0, -1))
check("a new name carries the offset (winter)", mb.stamp(winter) == "20260115-040000-0700")
check("a new name carries the offset (summer)", mb.stamp(summer) == "20260715-040000-0600")

for fname, kind in {"s-20260115-040000-0700.tar.gz": "clean", "s-20260115-040000+0100-live.tar.gz": "live",
                    "s-20260115-040000-0700-prerestore.tar.gz": "prerestore", "s-20260115-040000.tar.gz": "clean",
                    "s-20260115-040000-live.tar.gz": "live"}.items():
    check(f"read: {fname}", mb.kind_of("s", fname) == kind)
for fname in ("s-20260115-040000-07.tar.gz", "s-20260115-040000-0700-0700.tar.gz", "s-20260115-040000 0700.tar.gz",
              "s-20260115-040000-0700/../x.tar.gz", "t-20260115-040000-0700.tar.gz"):
    check(f"refused: {fname}", mb.kind_of("s", fname) is None)

check("a name with a zone gives the right moment", mb.made_at("s", "s-20260115-040000-0700.tar.gz") == winter)
check("the same clock time in another zone is another moment",
      mb.made_at("s", "s-20260115-040000+0100.tar.gz") == winter - 8 * 3600)
check("an old name is read as the computer's local time", mb.made_at("s", "s-20260115-040000.tar.gz") == winter)

# Newest first by the time in the name, old and new names mixed. As text, 04:00 +0100 would sort before 03:30 -0700,
# but it is seven and a half hours earlier.
mb.BACKUPS.mkdir(parents=True, exist_ok=True)
names = ["s-20260114-040000.tar.gz", "s-20260115-040000+0100.tar.gz", "s-20260115-033000-0700.tar.gz",
         "s-20260113-040000-0700.tar.gz"]
for n in names:
    (mb.BACKUPS / n).write_bytes(b"x")
got = [b["name"] for b in mb.list_backups("s")]
check("newest first by the time in the name, old and new names mixed",
      got == ["s-20260115-033000-0700.tar.gz", "s-20260115-040000+0100.tar.gz", "s-20260114-040000.tar.gz",
              "s-20260113-040000-0700.tar.gz"])

for bad in ("s-20261399-000000-0700.tar.gz", "s-20260115-040000+9999.tar.gz"):
    (mb.BACKUPS / bad).write_bytes(b"x")
    try:
        got = [b["name"] for b in mb.list_backups("s")]
        check(f"a name that is no real date does not break the list: {bad}", got[-1] == bad)
    except ValueError:
        check(f"a name that is no real date does not break the list: {bad}", False)
    try:
        mb.choose_keep(names + [bad], 1, 5)
        check(f"nor the weekly pick: {bad}", True)
    except ValueError:
        check(f"nor the weekly pick: {bad}", False)
    (mb.BACKUPS / bad).unlink()

weekly = ["s-20260115-040000-0700.tar.gz", "s-20260108-040000.tar.gz", "s-20260101-040000-0700.tar.gz"]
check("the weekly pick reads dates from both kinds of name", mb.choose_keep(weekly, 1, 2) == set(weekly))

check("the off-box copy takes the new names", all(mo.NAME.fullmatch(n) for n in
      ("s-20260115-040000-0700.tar.gz", "s-20260115-040000+0100-prerestore.tar.gz", "s-20260115-040000.tar.gz")))
check("the off-box copy still skips quick copies", not mo.NAME.fullmatch("s-20260115-040000-0700-live.tar.gz"))

print(f"\nfailures: {failures}")
sys.exit(1 if failures else 0)
