#!/usr/bin/env python3
"""Checks the player-count ask (mcsbackup.players_online) against answers a mod could send: a varint that never
ends, deeply nested JSON and a port that doesn't fit. Each must give None (not known), never an error, because
backups ask this before warning players and the web page asks it for the player count.
Listens only on 127.0.0.1, on a port the system picks.

Safe to run anywhere:  python3 -I tests/safe/status-ping.py
"""
import json
import socket
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsbackup as mb  # noqa: E402
import mcsfetch as mf  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def varint(n):
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        if not n:
            return out + bytes([b])
        out += bytes([b | 0x80])


def answer(data):
    """A status answer: packet length, packet id 0, then the JSON as a string."""
    return varint(len(data) + len(varint(len(data))) + 1) + b"\x00" + varint(len(data)) + data


def ask(payload):
    """Start a fake server that sends payload to the first one to ask, then ask it."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def run():
        c, _ = srv.accept()
        c.recv(100)
        c.sendall(payload)
        c.close()
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    mf.read_prop = lambda *a: str(port)
    return mb.players_online("x")


check("a normal answer", ask(answer(json.dumps({"players": {"online": 3, "max": 20}}).encode())) == 3)
check("a varint that never ends", ask(b"\x80" * 50) is None)
check("deeply nested JSON", ask(answer(b"[" * 100000 + b"]" * 100000)) is None)
check("JSON of the wrong shape", ask(answer(b'{"players": [1]}')) is None)
mf.read_prop = lambda *a: "99999"
check("a port over 65535", mb.players_online("x") is None)
mf.read_prop = lambda *a: "0"
check("port 0", mb.players_online("x") is None)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
