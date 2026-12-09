#!/usr/bin/env python3
"""Checks the machine-at-a-glance sums (#18): reading -Xmx, the memory notice, the low-disk line and the folder count.
Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/machine.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsmachine as m  # noqa: E402

failures = 0
G = 1 << 30


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


### -Xmx in the RAM= line
check("-Xmx4G", m.xmx_bytes("-Xmx4G -Xms4G") == 4 * G)
check("-Xmx4096M", m.xmx_bytes("-Xms1G -Xmx4096M") == 4 * G)
check("lower case unit", m.xmx_bytes("-Xmx2g") == 2 * G)
check("the last -Xmx wins", m.xmx_bytes("-Xmx2G -Xmx6G") == 6 * G)
check("no -Xmx", m.xmx_bytes("-Xms4G") is None)
check("empty line", m.xmx_bytes("") is None)
check("not glued to another word", m.xmx_bytes("-XX:Foo-Xmx4G") is None)


### the memory notice
def srv(running, enabled, xmx, memory=None):
    return {"running": running, "enabled": enabled, "xmx": xmx, "memory": memory}


check("fits", m.memory_short([srv(True, False, 4 * G, 4 * G)], 2 * G) == 0)
check("a running server's own use counts as its room",
      m.memory_short([srv(True, True, 4 * G, 4 * G), srv(False, True, 4 * G)], 3 * G) == 1 * G)
check("stopped, not at boot: not counted", m.memory_short([srv(False, False, 64 * G)], 1 * G) == 0)
check("stopped but starts at boot: counted", m.memory_short([srv(False, True, 8 * G)], 4 * G) == 4 * G)
check("no -Xmx counts as nothing", m.memory_short([srv(True, True, None, G)], 0) == 0)
snap = {"mem_available": G, "disk_free": 5 * G, "disk_low": False}
check("notice when short", [n["id"] for n in m.notices(snap, [srv(False, True, 2 * G)])] == ["machine:memory"])
check("no notice when it fits", m.notices(snap, [srv(False, True, G // 2)]) == [])

### low disk: 10% of the disk, capped at twice the memory (maintainer, 2026-12-07)
check("small disk: 10%", m.disk_low_at(100 * G, 16 * G) == 10 * G)
check("big disk: capped at 2x memory", m.disk_low_at(4000 * G, 16 * G) == 32 * G)
check("memory unknown: 10%", m.disk_low_at(100 * G, 0) == 10 * G)

### /proc/meminfo
with tempfile.NamedTemporaryFile("w", delete=False) as f:
    f.write("MemTotal:       16000000 kB\nMemFree:  1000 kB\nMemAvailable:    8000000 kB\nSwapTotal: 2000 kB\nSwapFree: 500 kB\n")
info = m.meminfo(f.name)
os.unlink(f.name)
check("meminfo reads total and available", info["mem_total"] == 16000000 * 1024 and info["mem_available"] == 8000000 * 1024)
check("meminfo swap used", info["swap_used"] == 1500 * 1024)
check("meminfo missing file: zeros", m.meminfo("/nonexistent/meminfo")["mem_total"] == 0)

### folder size never follows a link out
top = Path(tempfile.mkdtemp())
(top / "a").mkdir()
(top / "a" / "f").write_bytes(b"x" * 100000)
outside = Path(tempfile.mkdtemp())
(outside / "big").write_bytes(b"y" * 3000000)
(top / "link").symlink_to(outside)
(top / "loop").symlink_to(top)
size = m.folder_size(top)
check("folder size counts the file", size >= 100000)
check("folder size does not follow links", size < 3000000)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
