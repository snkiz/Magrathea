"""The whole machine at a glance, for the top bar and the server header (#18).

Reads only: /proc/meminfo (memory and swap), the load average, free space on the disk holding the data folder, and
how much room each server's folder takes. Nothing is changed and nothing leaves the machine.

Folder sizes take a while to add up on a big world, so they are counted in the background, at most once a minute,
and the page gets the last count. The first answer after MCSweb starts has no sizes yet.

Two notices come from here:
  * memory: the memory settings (-Xmx) of the servers that run now or start at boot add up to more than the machine
    can give them. Servers that run now already hold their memory, so what they use counts as theirs, on top of what
    is free. Stopped servers that don't start at boot are not counted.
  * disk: free space is below 10% of the disk, but never asks for more than twice the machine's memory, so a very
    big disk doesn't warn with plenty left (the maintainer's rule, 2026-12-07).
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path

SIZE_EVERY = 60          # seconds between counts of the server folders
XMX_RE = re.compile(r"(?:^|\s)-Xmx([0-9]{1,9})([kKmMgGtT]?)(?=\s|$)")
UNITS = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}

_sizes: dict[str, int] = {}
_sizes_at = 0.0
_counting = threading.Lock()


### Memory and swap ---------------------------------------------------------------------------------
def meminfo(path: str = "/proc/meminfo") -> dict:
    """Gives: total and available memory, total and used swap, in bytes. Missing lines count as 0."""
    vals: dict[str, int] = {}
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            for line in f:
                m = re.match(r"^(\w+):\s+([0-9]+)\s*kB", line)
                if m:
                    vals[m.group(1)] = int(m.group(2)) * 1024
    except OSError:
        pass
    total, avail = vals.get("MemTotal", 0), vals.get("MemAvailable", vals.get("MemFree", 0))
    swap_total = vals.get("SwapTotal", 0)
    return {"mem_total": total, "mem_available": avail, "swap_total": swap_total,
            "swap_used": max(0, swap_total - vals.get("SwapFree", 0))}


def xmx_bytes(ram_line: str) -> int | None:
    """Gives: the -Xmx in a server's RAM= setting, in bytes, or None if there is none.
    The last one wins, as it does for Java."""
    found = XMX_RE.findall(ram_line or "")
    if not found:
        return None
    num, unit = found[-1]
    return int(num) * UNITS[unit.lower()]


### Disk ---------------------------------------------------------------------------------------------
def disk(path: Path) -> dict:
    """Gives: total and free bytes on the disk holding path, or zeros if it can't be read."""
    try:
        u = shutil.disk_usage(path)
        return {"disk_total": u.total, "disk_free": u.free}
    except OSError:
        return {"disk_total": 0, "disk_free": 0}


def disk_low_at(disk_total: int, mem_total: int) -> int:
    """Gives: the free space below which the disk counts as low. 10% of the disk, capped at twice the memory."""
    tenth = disk_total // 10
    return min(tenth, 2 * mem_total) if mem_total else tenth


def folder_size(top: Path) -> int:
    """Gives: the bytes the files under top take. Links are counted as links, never followed, so a link to
    somewhere else can't make the count wander off or loop. Files that vanish mid-count are skipped."""
    total, stack = 0, [str(top)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_blocks * 512  # room taken on disk
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _count(folders: dict[str, Path]) -> None:
    global _sizes, _sizes_at
    try:
        _sizes = {name: folder_size(p) for name, p in folders.items()}
        _sizes_at = time.time()
    finally:
        _counting.release()


def sizes(folders: dict[str, Path]) -> dict[str, int]:
    """Gives: the last count of each server folder's size. Starts a new count in the background when the last one
    is more than a minute old, unless one is already running."""
    if time.time() - _sizes_at > SIZE_EVERY and _counting.acquire(blocking=False):
        threading.Thread(target=_count, args=(dict(folders),), daemon=True).start()
    return {k: v for k, v in _sizes.items() if k in folders}


### The page's answer and the notices -------------------------------------------------------------------
def snapshot(data_folder: Path) -> dict:
    """Gives: memory, swap, load average, CPU count and disk, for GET /api/machine."""
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    out = {**meminfo(), **disk(data_folder), "load": load, "cpus": os.cpu_count() or 1}
    out["disk_low"] = bool(out["disk_total"]) and out["disk_free"] < disk_low_at(out["disk_total"], out["mem_total"])
    return out


def memory_short(servers: list[dict], mem_available: int) -> int:
    """Gives: how many bytes the counted servers' -Xmx settings go over what the machine can give them (0 if they fit).
    Each server: {"running": bool, "enabled": bool, "xmx": bytes or None, "memory": bytes in use now or None}.
    Counted: servers that run now or start at boot. A running server's own use counts as room it already has."""
    want = sum(s["xmx"] or 0 for s in servers if s["running"] or s["enabled"])
    room = mem_available + sum(s["memory"] or 0 for s in servers if s["running"])
    return max(0, want - room)


def fmt(n: int) -> str:
    return f"{n / (1 << 30):.1f} GB" if n >= 1 << 30 else f"{n / (1 << 20):.0f} MB"


def notices(snap: dict, servers: list[dict]) -> list[dict]:
    out = []
    short = memory_short(servers, snap["mem_available"])
    if short:
        out.append({"id": "machine:memory", "level": "warn", "server": None, "tab": None, "howto": None,
                    "text": f"The memory settings of the servers that run now or start at boot add up to {fmt(short)} more "
                            "than this machine has free. They may run slowly, or the system may stop one. Lower a server's "
                            "Memory setting (Mods & jar tab, Runtime), or run fewer at once. Java also needs a little more than "
                            "its setting."})
    if snap["disk_low"]:
        out.append({"id": "machine:disk", "level": "warn", "server": None, "tab": None, "howto": None,
                    "text": f"The disk holding the servers and backups has {fmt(snap['disk_free'])} free. When it fills up, "
                            "worlds and backups can be damaged. Delete old backups or files you don't need, or make room."})
    return out
