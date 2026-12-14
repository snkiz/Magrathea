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
check("settings the page doesn't list are left out (forwarding is MCSproxy's, #50)",
      "player-info-forwarding-mode" not in got and "config-version" not in got)
check("the servers behind it, the try order and the forced hosts",
      velo.servers(d) == {"servers": {"lobby": "127.0.0.1:30066", "factions": "127.0.0.1:30067"}, "try": ["lobby"],
                          "forced": {"lobby.example.com": ["lobby"]}})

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

print("-- the chain: which servers are behind the proxy, and where ViaVersion is")
toml.write_text(TOML.replace('\tfactions = "127.0.0.1:30067"', '\tfactions = "127.0.0.1:30067"\n\tfriends = "10.8.0.2:25565"'), encoding="utf-8")
mf.used_ports = lambda skip=None: {30066: "lobby", 25565: "door"}
mf.INSTANCES = d.parent
lobby = d.parent / "lobby"
lobby.mkdir()
mf.save_meta(lobby, {"type": "paper", "mc": "26.3", "loader": "paper"})
(lobby / "server.properties").write_text("server-port=30066\nenable-status=true\n")
c = velo.chain(d, "door")
rows = {r["name"]: r for r in c["servers"]}
check("a server here is matched by its port", rows["lobby"]["instance"] == "lobby" and rows["lobby"]["mc"] == "paper 26.3")
check("a port nothing here uses, and an address elsewhere, match nothing",
      rows["factions"]["instance"] is None and rows["friends"]["instance"] is None)
check("no ViaVersion anywhere: nothing to say", c["via"] is None and not c["notes"])

(d / "plugins").mkdir()
(d / "plugins" / "ViaVersion-5.12.3.jar").write_bytes(b"x")
(lobby / "plugins").mkdir()
(lobby / "plugins" / "ViaVersion-5.12.3.jar").write_bytes(b"x")
c = velo.chain(d, "door")
check("ViaVersion found by file name, on the proxy and on the server", c["via"] == "ViaVersion" and c["servers"][0]["via"] == "ViaVersion")
check("two copies in one chain: a warning that says which to keep",
      len(c["notes"]) == 1 and "on the proxy and on lobby" in c["notes"][0] and "Keep the proxy's copy" in c["notes"][0])

(lobby / "plugins" / "ViaVersion-5.12.3.jar").unlink()
(lobby / "server.properties").write_text("server-port=30066\nenable-status=false\n")
c = velo.chain(d, "door")
check("ViaVersion on the proxy and enable-status off behind it: a warning about \"Outdated client\"",
      len(c["notes"]) == 1 and "lobby has enable-status=false" in c["notes"][0])

meta = mf.load_meta(d)
meta["mods"] = {"direct:geyser": {"title": "Geyser", "file": "Geyser-Velocity.jar"}}
mf.save_meta(d, meta)
(lobby / "server.properties").write_text("server-port=30066\n")
c = velo.chain(d, "door")
check("Geyser and ViaVersion both on the proxy is fine (the maintainer's test, 2026-12-09): no note",
      c["geyser"] == "Geyser" and not c["notes"])
check("reading the chain changes no file", (lobby / "server.properties").read_text() == "server-port=30066\n")

print("-- Floodgate's key and FabricProxy-Lite")
(d / "plugins" / "floodgate").mkdir(parents=True)
(d / "plugins" / "floodgate-velocity.jar").write_bytes(b"x")
(d / "plugins" / "floodgate" / "key.pem").write_bytes(b"proxy key")
c = velo.chain(d, "door")
check("Floodgate on the proxy, not on the server: said", any("not on lobby" in n for n in c["notes"]))
(lobby / "plugins" / "floodgate-spigot.jar").write_bytes(b"x")
(lobby / "plugins" / "floodgate").mkdir()
(lobby / "plugins" / "floodgate" / "key.pem").write_bytes(b"its own key")
c = velo.chain(d, "door")
check("a different key on the server: copy the proxy's", any("Floodgate key is not the proxy's" in n for n in c["notes"]))
(lobby / "plugins" / "floodgate" / "key.pem").write_bytes(b"proxy key")
c = velo.chain(d, "door")
check("the same key: nothing to say", not any("Floodgate" in n for n in c["notes"]))
check("the key itself is never in the answer", b"proxy key".decode() not in str(c))
mf.save_meta(lobby, {"type": "fabric", "mc": "26.3", "loader": "fabric"})
(lobby / "mods").mkdir()
(lobby / "mods" / "Floodgate-Fabric-2.2.5.jar").write_bytes(b"x")
(lobby / "config" / "floodgate").mkdir(parents=True)
(lobby / "config" / "floodgate" / "key.pem").write_bytes(b"proxy key")
c = velo.chain(d, "door")
check("a Fabric server without FabricProxy-Lite: said", any("without FabricProxy-Lite" in n for n in c["notes"]))
check("Fabric's Floodgate key is found in config/floodgate", not any("Floodgate key" in n for n in c["notes"]))
(lobby / "mods" / "FabricProxy-Lite-2.10.1.jar").write_bytes(b"x")
check("with FabricProxy-Lite: nothing to say", not velo.chain(d, "door")["notes"])

print("-- copying the proxy's Floodgate key")
(lobby / "config" / "floodgate" / "key.pem").write_bytes(b"old key")
where = velo.copy_floodgate_key(d, "door", "lobby")
k = lobby / "config" / "floodgate" / "key.pem"
check("a Fabric server gets it in config/floodgate", where == "config/floodgate/key.pem" and k.read_bytes() == b"proxy key")
check("readable by its owner only", (k.stat().st_mode & 0o777) == 0o600)
check("now the chain sees the same key", all(r.get("key_same") for r in velo.chain(d, "door")["servers"] if r["instance"]))
other = d.parent / "stranger"
other.mkdir()
mf.save_meta(other, {"type": "paper", "mc": "26.3", "loader": "paper"})
check("a server the proxy doesn't list: refused", refused(lambda: velo.copy_floodgate_key(d, "door", "stranger"), "not a server"))
check("...and nothing written there", not (other / "plugins").exists())
k.unlink()
(lobby / "config" / "floodgate").rmdir()
(lobby / "config" / "floodgate").symlink_to(other)
check("a link on the way to the key: refused", refused(lambda: velo.copy_floodgate_key(d, "door", "lobby"), "is a link"))
(lobby / "config" / "floodgate").unlink()
(d / "plugins" / "floodgate" / "config.yml").write_text("key-file-name: ../../evil.pem\n")
check("a key file name that is a path: refused", refused(lambda: velo.copy_floodgate_key(d, "door", "lobby"), "not a plain file name"))
(d / "plugins" / "floodgate" / "config.yml").write_text("key-file-name: other.pem\n")
check("no key on the proxy yet: says to start it once", refused(lambda: velo.copy_floodgate_key(d, "door", "lobby"), "start the proxy once"))
(d / "plugins" / "floodgate" / "config.yml").unlink()
velo.copy_floodgate_key(d, "door", "lobby")
check("a missing floodgate folder on the server is made", (lobby / "config" / "floodgate" / "key.pem").read_bytes() == b"proxy key")

print()
print("velocity-settings:", "all passed" if not failures else f"{failures} failed")
sys.exit(1 if failures else 0)
