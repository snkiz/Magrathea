#!/usr/bin/env python3
"""Checks MCSproxy link and unlink (mcsproxy.py, #50): every file a link changes, the refusals (with nothing written),
and an unlink that puts the server's files back exactly. Touches only a temporary folder; no network.

Safe to run anywhere:  python3 -I tests/safe/proxy-link.py
"""
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()
os.environ["MCS_HOME"] = data.name  # before the import: the tools read it once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402
import mcsproxy as px  # noqa: E402
import mcsrcon as mr  # noqa: E402
import mcsvelocity as velo  # noqa: E402

failures = 0
# The parts of Velocity's own default file (4.3.1) that link changes, in its own layout: lists over several lines.
TOML = '''config-version = "2.7"
bind = "0.0.0.0:25565"
online-mode = true
# - "modern":      Forward player IPs and UUIDs as part of the login process using
player-info-forwarding-mode = "NONE"
forwarding-secret-file = "forwarding.secret"

[servers]
# Configure your servers here. Each key represents the server's name, and the value
# represents the IP address of the server to connect to.
lobby = "127.0.0.1:30066"
factions = "127.0.0.1:30067"
minigames = "127.0.0.1:30068"

# In what order we should try servers when a player logs in or is kicked from a server.
try = [
    "lobby"
]

[forced-hosts]
# Configure your forced hosts here.
"lobby.example.com" = [
    "lobby"
]
"factions.example.com" = [
    "factions"
]
"minigames.example.com" = [
    "minigames"
]

[advanced]
compression-threshold = 256
'''
# As Paper 1.21.4 writes it on its first start (only the part around proxies).
PAPER = '''packet-limiter:
  overrides: {}
proxies:
  bungee-cord:
    online-mode: true
  proxy-protocol: false
  velocity:
    enabled: false
    online-mode: true
    secret: ''
scoreboards:
  save-empty-scoreboard-teams: true
'''
# FabricProxy-Lite's settings (its ModConfig fields, written by toml4j).
FPL = '''hackOnlineMode = true
hackEarlySend = false
hackMessageChain = true
disconnectMessage = "This server requires you to connect with Velocity."
secret = ""
'''
PROPS = "#Minecraft server properties\nenable-status=false\nmotd=A Minecraft Server\nonline-mode=true\nserver-port={}\n"


def check(what: str, ok: bool) -> None:
    global failures
    failures += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def run(fn, *args) -> tuple[int | None, str, str]:
    """(return code or None if refused, what it printed, the refusal or warnings)"""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = fn(*args)
        except mf.McsError as e:
            return None, out.getvalue(), str(e)
    return rc, out.getvalue(), err.getvalue()


def snapshot() -> dict:
    root = Path(data.name)
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mode & 0o777)
            for p in root.rglob("*") if p.is_file()}


home = Path(data.name) / "instance"


def server(name: str, kind: str, port: int, files: dict | None = None) -> Path:
    d = home / name
    d.mkdir(parents=True)
    mf.save_meta(d, {"type": kind, "mc": "26.3"} if kind != "velocity" else {"type": kind, "port": port})
    if kind == "velocity":
        (d / "velocity.toml").write_text(TOML.replace("25565", str(port)), encoding="utf-8")
    else:
        (d / "server.properties").write_text(PROPS.format(port), encoding="utf-8")
    for rel, text in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")
    return d


door = server("door", "velocity", 25565)
survival = server("survival", "paper", 30070, {"config/paper-global.yml": PAPER})
creative = server("creative", "fabric", 30071, {"config/FabricProxy-Lite.toml": FPL,
                                                 "mods/FabricProxy-Lite-2.12.0.jar": "", "mods/fabric-api-0.1.jar": ""})
plain = server("plain", "vanilla", 30072)
fresh = server("fresh", "paper", 30073)  # never started: no config/paper-global.yml yet
nofpl = server("nofpl", "fabric", 30074, {"config/FabricProxy-Lite.toml": FPL})
before = snapshot()

print("-- reading velocity.toml's own layout")
got = velo.servers(door)
check("try over several lines is read", got["try"] == ["lobby"])
check("forced hosts in quotes are read", got["forced"]["lobby.example.com"] == ["lobby"])
check("only Velocity's examples: recognised", velo.only_examples(got))

print("-- refusals write nothing")
for what, args, words in [
    ("a vanilla server has no forwarding", ("plain", "door"), "vanilla has no forwarding"),
    ("a proxy is not a game server", ("door", "door"), "is a proxy itself"),
    ("a game server is not a proxy", ("survival", "creative"), "not a Velocity proxy"),
    ("never started: start it once first", ("fresh", "door"), "start it once, stop it, then link"),
    ("Fabric without FabricProxy-Lite: says how to add it", ("nofpl", "door"), "MCSfetch add nofpl fabricproxy-lite"),
    ("no such server", ("nothere", "door"), "no instance called"),
]:
    rc, _, said = run(px.link, *args)
    check(what, rc is None and words in said)
check("and nothing changed on disk", snapshot() == before)

toml = door / "velocity.toml"
toml.write_text(TOML.replace('"NONE"', '"legacy"'), encoding="utf-8")
rc, _, said = run(px.link, "survival", "door")
check("legacy forwarding is not switched under other servers", rc is None and "modern forwarding only" in said)
toml.write_text(TOML.replace('"forwarding.secret"', '"../secret"'), encoding="utf-8")
rc, _, said = run(px.link, "survival", "door")
check("a secret file outside the proxy's folder is refused", rc is None and "not a plain file name" in said)
toml.write_text(TOML, encoding="utf-8")
(door / "forwarding.secret").write_text("has a 'quote' in it", encoding="utf-8")
rc, _, said = run(px.link, "survival", "door")
check("a secret with quotes or spaces is not copied", rc is None and "won't copy" in said)
(door / "forwarding.secret").unlink()
(survival / "config" / "paper-global.yml").write_text(PAPER.replace("    secret: ''\n", ""), encoding="utf-8")
rc, _, said = run(px.link, "survival", "door")
check("a paper-global.yml without the secret line is not guessed at", rc is None and "no proxies: velocity: secret" in said)
(survival / "config" / "paper-global.yml").write_text(PAPER, encoding="utf-8")
outside = Path(data.name) / "outside.yml"
outside.write_text(PAPER, encoding="utf-8")
(survival / "config" / "paper-global.yml").rename(survival / "config" / "real.yml")
os.symlink(outside, survival / "config" / "paper-global.yml")
rc, _, said = run(px.link, "survival", "door")
check("a link where paper-global.yml should be is not followed", rc is None and "is a link" in said)
(survival / "config" / "paper-global.yml").unlink()
(survival / "config" / "real.yml").rename(survival / "config" / "paper-global.yml")
outside.unlink()
check("still nothing changed", snapshot() == before)

print("-- link a Paper server: the first link, on Velocity's untouched file")
rc, said, warned = run(px.link, "survival", "door")
check("it works", rc == 0)
secret = (door / "forwarding.secret").read_text(encoding="utf-8")
check("the proxy gets a new random secret, readable only by minecraft",
      px.SECRET_RE.fullmatch(secret) and (door / "forwarding.secret").stat().st_mode & 0o777 == 0o600)
paper = (survival / "config" / "paper-global.yml")
text = paper.read_text(encoding="utf-8")
check("paper-global.yml: forwarding on, with the proxy's secret",
      f"  velocity:\n    enabled: true\n    online-mode: true\n    secret: '{secret}'\n" in text)
check("and only those lines changed", text.replace("enabled: true", "enabled: false").replace(f"'{secret}'", "''") == PAPER)
check("paper-global.yml is readable only by minecraft", paper.stat().st_mode & 0o777 == 0o600)
props = mr.values((survival / "server.properties").read_text(encoding="utf-8"))
check("server.properties: 127.0.0.1, online-mode off, enable-status on",
      (props["server-ip"], props["online-mode"], props["enable-status"]) == ("127.0.0.1", "false", "true"))
t = toml.read_text(encoding="utf-8")
check("velocity.toml: modern forwarding", 'player-info-forwarding-mode = "modern"' in t)
check("Velocity's examples and their forced hosts are gone", "lobby" not in t and "example.com" not in t)
check("the server is in [servers], where the examples were", '# represents the IP address of the server to connect to.\n'
      'survival = "127.0.0.1:30070"\n' in t)
check("try is the server, so players have somewhere to land", 'try = ["survival"]' in t)
check("comments and other settings are kept", "# In what order we should try" in t and "compression-threshold = 256" in t)
meta = mf.load_meta(survival)
check("mcs.json keeps what to put back, and never the secret",
      meta["proxy_link"]["proxy"] == "door" and secret not in (survival / "mcs.json").read_text())
check("the online-mode start check is satisfied", mr.open_offline(props, survival) == "")
check("the secret is not printed", secret not in said + warned)
check("behind the proxy, players are looked up as real accounts (#108)", mf.real_accounts(survival))
(plain / "server.properties").write_text(PROPS.format(30072).replace("online-mode=true", "online-mode=false"))
check("a plain offline server, with no forwarding, knows names only", not mf.real_accounts(plain))
(plain / "server.properties").write_text(PROPS.format(30072))

rc, _, said = run(px.link, "survival", "door")
check("linking twice: says to unlink first", rc is None and "unlink survival first" in said)

print("-- link a Fabric server: the second link")
rc, said, warned = run(px.link, "creative", "door")
check("it works", rc == 0)
f = (creative / "config" / "FabricProxy-Lite.toml").read_text(encoding="utf-8")
check("FabricProxy-Lite: the same secret", f'secret = "{secret}"' in f and f.replace(f'"{secret}"', '""') == FPL)
check("FabricProxy-Lite.toml is readable only by minecraft",
      (creative / "config" / "FabricProxy-Lite.toml").stat().st_mode & 0o777 == 0o600)
t = toml.read_text(encoding="utf-8")
check("added after the first server; try left as it was",
      'survival = "127.0.0.1:30070"\ncreative = "127.0.0.1:30071"\n' in t and 'try = ["survival"]' in t)
check("the existing secret is reused, not replaced", (door / "forwarding.secret").read_text() == secret)
rc, said, _ = run(px.cmd_list)
check("list shows both", "creative is behind door" in said and "survival is behind door" in said)

print("-- a server velocity.toml already lists under another name")
other = server("other", "paper", 30075, {"config/paper-global.yml": PAPER})
t = toml.read_text(encoding="utf-8").replace('creative = "127.0.0.1:30071"\n',
                                             'creative = "127.0.0.1:30071"\n"my.hub" = "127.0.0.1:30075"\n')
toml.write_text(t, encoding="utf-8")
rc, said, _ = run(px.link, "other", "door")
check("its entry is used, not doubled", rc == 0 and "already lists other as my.hub" in said
      and toml.read_text().count("30075") == 1 and mf.load_meta(other)["proxy_link"]["name"] == "my.hub")
t = toml.read_text(encoding="utf-8").replace('try = ["survival"]', 'try = ["survival", "my.hub"]')
toml.write_text(t.replace("[forced-hosts]\n", '[forced-hosts]\n"hub.example.org" = ["my.hub"]\n'), encoding="utf-8")
keep = snapshot()
rc, _, said = run(px.unlink, "other")
check("unlink refuses while a forced host sends players there, and writes nothing",
      rc is None and "hub.example.org" in said and snapshot() == keep)
toml.write_text(t, encoding="utf-8")
rc, said, _ = run(px.unlink, "other")
check("then unlink takes the quoted name out of [servers] and try",
      rc == 0 and "my.hub" not in toml.read_text() and 'try = ["survival"]' in toml.read_text())

print("-- a name already used for another address")
clash = server("clash", "paper", 30076, {"config/paper-global.yml": PAPER})
toml.write_text(toml.read_text().replace('creative = "127.0.0.1:30071"\n',
                                         'creative = "127.0.0.1:30071"\nclash = "10.8.0.2:25565"\n'), encoding="utf-8")
rc, _, said = run(px.link, "clash", "door")
check("refused, not overwritten", rc is None and "already has a server called clash" in said)

print("-- unlink puts the server's files back exactly")
rc, said, warned = run(px.unlink, "survival")
check("it works", rc == 0)
check("server.properties is as it was", (survival / "server.properties").read_bytes() == before[
    "instance/survival/server.properties"][0])
check("paper-global.yml is as it was (secret taken out)", paper.read_text(encoding="utf-8") == PAPER)
check("mcs.json has no link any more", "proxy_link" not in mf.load_meta(survival))
t = toml.read_text(encoding="utf-8")
check("velocity.toml: survival taken out of [servers] and try", "survival" not in t and "try = []" in t)
check("says players have nowhere to land now", "nowhere to land" in warned)
check("the proxy's secret is left for the other servers", (door / "forwarding.secret").read_text() == secret)

(door / "velocity.toml").rename(door / "velocity.toml.gone")
rc, said, warned = run(px.unlink, "creative")
check("unlink still works when the proxy has no velocity.toml", rc == 0 and "nothing to change there" in warned)
check("Fabric: says FabricProxy-Lite is still there", "MCSfetch remove creative fabricproxy-lite" in warned)
check("FabricProxy-Lite.toml is as it was", (creative / "config" / "FabricProxy-Lite.toml").read_text() == FPL)
check("server.properties is as it was", (creative / "server.properties").read_bytes() == before[
    "instance/creative/server.properties"][0])
rc, _, said = run(px.unlink, "creative")
check("unlink twice: nothing to put back", rc is None and "nothing to put back" in said)

print()
print("proxy-link:", "all passed" if not failures else f"{failures} failed")
sys.exit(1 if failures else 0)
