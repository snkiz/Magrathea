#!/usr/bin/env python3
"""Checks the Velocity settings page's file work (mcsvelocity.py): reading velocity.toml, changing one line at a time
with every comment kept, and refusing what it shouldn't change. Touches only a temporary folder; no network.

Safe to run anywhere:  python3 -I tests/safe/velocity-settings.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()
os.environ["MCS_HOME"] = data.name  # before the import: the tools read it once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402
import mcsvelocity as velo  # noqa: E402

failures = 0
# The shape of Velocity's own file: comments, top-level settings, then [sections] with tab-indented lines.
TOML = '''# Config version. Do not change this
config-version = "2.9"
# What port should the proxy be bound to?
bind = "0.0.0.0:25565"
# Only MiniMessage format is accepted.
motd = "<aqua>A Velocity Server"
show-max-players = 500
online-mode = true
player-info-forwarding-mode = "modern"
forwarding-secret-file = "forwarding.secret"

[servers]
\t# Configure your servers here.
\tlobby = "127.0.0.1:30066"
\tfactions = "127.0.0.1:30067"
\ttry = ["lobby"]

[forced-hosts]
\t"lobby.example.com" = ["lobby"]

[advanced]
\t# How fast (in milliseconds) are clients allowed to connect after the last connection?
\tlogin-ratelimit = 3000
\thaproxy-protocol = false

[query]
\tenabled = false
\tport = 25565
'''


def check(what: str, ok: bool) -> None:
    global failures
    failures += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def refused(fn, words: str) -> bool:
    try:
        fn()
    except mf.McsError as e:
        return words in str(e)
    return False


d = Path(data.name) / "instance" / "door"
d.mkdir(parents=True)
toml = d / "velocity.toml"
mf.used_ports = lambda skip=None: {30066: "lobby"} if skip != "lobby" else {}

print("-- before the jar: no file")
check("a plain message, not a crash", refused(lambda: velo.read(d), "no velocity.toml yet"))

print("-- reading")
toml.write_text(TOML, encoding="utf-8")
got = {r["key"]: r for r in velo.read(d)}
check("top-level settings, as the page shows them", got["motd"]["value"] == "<aqua>A Velocity Server"
      and got["online-mode"]["value"] == "true" and got["show-max-players"]["value"] == "500")
check("section settings get their section's name", got["advanced.login-ratelimit"]["value"] == "3000"
      and got["query.port"]["value"] == "25565")
check("settings the page doesn't list are left out (forwarding waits for #89)",
      "player-info-forwarding-mode" not in got and "config-version" not in got)
check("the servers behind it, and the try order, for showing only",
      velo.servers(d) == {"servers": {"lobby": "127.0.0.1:30066", "factions": "127.0.0.1:30067"}, "try": ["lobby"]})

print("-- changing: one line each, the rest of the file as it was")
velo.write(d, {"motd": 'Say "hi" \\o/', "advanced.login-ratelimit": "1000", "online-mode": "false"})
after = toml.read_text(encoding="utf-8")
changed = [(a, b) for a, b in zip(TOML.splitlines(), after.splitlines()) if a != b]
check("exactly three lines changed, comments and order kept", len(changed) == 3 and len(after.splitlines()) == len(TOML.splitlines()))
check("the section line keeps its tab", "\tlogin-ratelimit = 1000" in after)
check("quotes and backslashes are written so TOML reads them back", 'motd = "Say \\"hi\\" \\\\o/"' in after)
check("...and read back as typed", {r["key"]: r for r in velo.read(d)}["motd"]["value"] == 'Say "hi" \\o/')

print("-- Windows line endings stay Windows line endings")
toml.write_bytes(TOML.replace("\n", "\r\n").encode())
velo.write(d, {"query.enabled": "true"})
raw = toml.read_bytes()
check("CRLF kept", b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"") and b"\tenabled = true\r\n" in raw)
toml.write_text(TOML, encoding="utf-8")

print("-- refusals: nothing is written")
before = toml.read_text(encoding="utf-8")
check("a setting the page doesn't list", refused(lambda: velo.write(d, {"forwarding-secret-file": "x"}), "can't be changed"))
check("a made-up setting", refused(lambda: velo.write(d, {"advanced.no-such-thing": "1"}), "can't be changed"))
check("a listed setting this file doesn't have is not added", refused(lambda: velo.write(d, {"announce-forge": "true"}), "not in this velocity.toml"))
check("a switch that isn't true/false", refused(lambda: velo.write(d, {"online-mode": "yes"}), "true or false"))
check("a number out of range", refused(lambda: velo.write(d, {"query.port": "80"}), "1024 to 65535"))
check("a number that isn't one", refused(lambda: velo.write(d, {"advanced.login-ratelimit": "3e3"}), "whole number"))
check("a second line smuggled into the motd", refused(lambda: velo.write(d, {"motd": "hi\nonline-mode = false"}), "one line"))
check("a bind that isn't address:port", refused(lambda: velo.write(d, {"bind": "example.com:25565"}), "must look like"))
check("a bind on a port a game server uses", refused(lambda: velo.write(d, {"bind": "0.0.0.0:30066"}), "already used by 'lobby'"))
check("one bad value stops the good ones too", refused(lambda: velo.write(d, {"motd": "ok", "online-mode": "maybe"}), "true or false"))
check("the file is untouched after all that", toml.read_text(encoding="utf-8") == before)
velo.write(d, {"bind": "127.0.0.1:25577"})
check("a good bind is written", 'bind = "127.0.0.1:25577"' in toml.read_text(encoding="utf-8"))

print("-- a value it can't read with certainty is shown, not changed")
toml.write_text(TOML.replace('motd = "<aqua>A Velocity Server"', 'motd = "line one\\nline two"'), encoding="utf-8")
m = {r["key"]: r for r in velo.read(d)}["motd"]
check("shown as it is in the file, locked", m.get("locked") is True and m["value"] == '"line one\\nline two"')
check("and refused if changed anyway", refused(lambda: velo.write(d, {"motd": "new"}), "change it in the file itself"))

print()
print("velocity-settings:", "all passed" if not failures else f"{failures} failed")
sys.exit(1 if failures else 0)
