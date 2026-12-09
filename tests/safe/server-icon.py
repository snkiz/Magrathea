#!/usr/bin/env python3
"""Checks the server icon check (#63): only a real 64 x 64 PNG named server-icon.png is served, never a link,
a folder, a pipe, a file that is too big or a picture of another size. Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/server-icon.py
"""
import os
import struct
import sys
import tempfile
import zlib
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


def png(width, height, extra=b""):
    """A small valid PNG of the given size, with extra bytes added before the end if asked."""
    raw = b"".join(b"\0" + b"\x80" * (3 * width) for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + extra + chunk(b"IEND", b""))


def folder_with(content=None):
    d = Path(tempfile.mkdtemp())
    if content is not None:
        (d / "server-icon.png").write_bytes(content)
    return d


good = folder_with(png(64, 64))
check("a 64 x 64 PNG is served", w.read_icon(good) is not None and w.read_icon(good)[0] == png(64, 64))
check("no file: none", w.read_icon(folder_with()) is None)
check("32 x 32: none", w.read_icon(folder_with(png(32, 32))) is None)
check("64 x 128: none", w.read_icon(folder_with(png(64, 128))) is None)
check("not a PNG: none", w.read_icon(folder_with(b"GIF89a" + b"\0" * 100)) is None)
check("too big: none", w.read_icon(folder_with(png(64, 64, extra=b"\0" * (w.ICON_MAX + 1)))) is None)

d = folder_with()
(d / "server-icon.png").symlink_to(good / "server-icon.png")
check("a link to a good icon: none", w.read_icon(d) is None)

d = folder_with()
(d / "server-icon.png").mkdir()
check("a folder with the name: none", w.read_icon(d) is None)

d = folder_with()
os.mkfifo(d / "server-icon.png")
check("a pipe with the name: none, and no hang", w.read_icon(d) is None)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
