#!/usr/bin/env python3
"""Checks a Velocity proxy: how one is made, its port, the jar step and what the web page lets in. No network: the
download is replaced by a small fake jar. Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/proxy.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()
os.environ["MCS_HOME"] = data.name  # before the import: the tools read it once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402
import mcsweb as w  # noqa: E402

failures = 0
INST = Path(data.name) / "instance"
# The start of Velocity's own default file: a comment, the version, the line that matters, another setting.
DEFAULT_TOML = ('# Config version. Do not change this\nconfig-version = "2.8"\n\n'
                '# What port should the proxy be bound to?\nbind = "0.0.0.0:25565"\n\nonline-mode = true\n')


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


def quiet(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = mf.main(argv)
    return rc, out.getvalue()


def fake_download(toml: str | None):
    """Stands in for the real download: writes a jar with (or without) Velocity's default settings inside."""
    def download(url, dest_dir, filename, hashes):
        with zipfile.ZipFile(Path(dest_dir) / filename, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Main-Class: com.velocitypowered.proxy.Velocity\r\n")
            if toml is not None:
                z.writestr("default-velocity.toml", toml)
        return "0" * 64
    return download


mf.resolve_jar = lambda kind, mc, experimental=False: {"mc": "4.3.1", "url": "u", "file": "velocity-4.3.1-45.jar",
                                   "hashes": {"sha256": "s"}, "java": 25, "note": ""}

### Making one
game = INST / "game"
game.mkdir(parents=True)
(game / "server.properties").write_text("server-port=25565\n")
d, note = mf.make_proxy("hub", 25566)
check("a free port: no warning", note == "")
meta = json.loads((d / "mcs.json").read_text())
check("a proxy is recorded as velocity, with its port waiting in mcs.json", meta == {"type": "velocity", "port": 25566})
check("no EULA, world or server.properties", not any((d / f).exists() for f in ("eula.txt", "server.properties", "world")))
conf = (d / "service.conf").read_text()
check("service.conf gets the proxy's small memory", f"\nRAM={mf.PROXY_RAM}\n" in conf)
check("...and PaperMC's flags for Velocity", f"\nARGS={mf.PROXY_ARGS}\n" in conf)
check("the folder is shared with the minecraft group (setgid)", oct(d.stat().st_mode & 0o7777) == "0o2770")
check("its port counts as taken", mf.used_ports().get(25566) == "hub")
check("so the next suggestion skips it", mf.suggest_port() == 25567)
door, note = mf.make_proxy("door", 25565)
check("the default port is Minecraft's own (the proxy is the door)", mf.PROXY_PORT == 25565)
check("a port a game server uses is allowed, with a note to move that server",
      "used by 'game'" in note and "moves to another port" in note and (door / "mcs.json").is_file())
check("the door note is what the New server form shows", mf.door_note(25565, skip="door") != "")
import shutil  # noqa: E402
shutil.rmtree(door)
check("an existing name is refused", refused(lambda: mf.make_proxy("hub", 25570), "already exists"))
check("a bad name is refused", refused(lambda: mf.make_proxy("../x", 25570), "names may only"))
check("a proxy is never asked to fill in server.properties", "Velocity proxy" in (mf.settings_blocker(d, "x.jar") or ""))

### A folder stays what it was made as
rc, out = quiet(["jar", "hub", "--type", "paper"])
check("a game server jar is refused in a proxy", rc == 1 and "is a Velocity proxy" in out)
rc, out = quiet(["jar", "game", "--type", "velocity"])
check("Velocity is refused in a game server's folder", rc == 1 and "is a game server" in out)
rc, out = quiet(["record", "game", "--type", "velocity", "--mc", "4.3.1"])
check("...and can't be recorded there either", rc == 1 and "is a game server" in out)

### The jar step writes velocity.toml with the port
mf.download = fake_download(DEFAULT_TOML)
rc, out = quiet(["jar", "hub", "--type", "velocity"])
toml = (d / "velocity.toml").read_text() if (d / "velocity.toml").exists() else ""
check("Velocity downloads into its proxy", rc == 0)
check("velocity.toml is Velocity's own default with only the port changed",
      toml == DEFAULT_TOML.replace("0.0.0.0:25565", "0.0.0.0:25566"))
meta = json.loads((d / "mcs.json").read_text())
check("mcs.json: velocity, its version, Velocity plugins, and the port note is gone",
      meta.get("type") == "velocity" and meta.get("mc") == "4.3.1" and meta.get("loader") == "velocity" and "port" not in meta)
check("its plugins go in plugins/", mf.target_dir(d, meta) == d / "plugins")
asked = []
mf.api_get = lambda platform, route="", params=None: asked.append(params) or {"hits": []}
mf.search_rows("luckperms", "4.3.1", "velocity")
facets = json.loads(asked[-1]["facets"])
check("plugin search: Velocity plugins, not filtered by Velocity's own version",
      ["categories:velocity"] in facets and ["project_type:plugin"] in facets and not any("versions:" in f[0] for f in facets))
check("the port is now read from velocity.toml", mf.game_port(d) == 25566)
check("service.conf points at the jar", "\nSERVER=velocity-4.3.1-45.jar\n" in (d / "service.conf").read_text())
(d / "velocity.toml").write_text(toml.replace(":25566", ":25599"))
check("an operator's change to bind is what counts", mf.game_port(d) == 25599 and mf.used_ports().get(25599) == "hub")
rc, out = quiet(["jar", "hub", "--type", "velocity"])
check("a second download leaves velocity.toml alone", ":25599" in (d / "velocity.toml").read_text())

### A jar without the default file: Velocity writes its own on first start, and Magrathea says so
mf.make_proxy("bare", 25580)
mf.download = fake_download(None)
rc, out = quiet(["jar", "bare", "--type", "velocity"])
check("no default file in the jar: still downloads, with a warning about 25565",
      rc == 0 and "25565" in out and not (INST / "bare" / "velocity.toml").exists())

### The web page
w.create_instance("web1", False, 25590, kind="proxy")
check("web: a proxy needs no EULA yes and no first player", mf.is_proxy(mf.load_meta(INST / "web1")))
check("web: the page knows it is a proxy", w.describe("web1")["proxy"] is True and w.describe("web1")["port"] == 25590)
files = w.list_files("hub")
check("web: a proxy's main folder lists its jar and velocity.toml",
      sorted(f["name"] for f in files["root"]) == ["velocity-4.3.1-45.jar", "velocity.toml"])
(game / "velocity.toml").write_text("x")
check("web: a game server's main folder lists jars only", w.list_files("game")["root"] == [])
try:
    w.api_properties(None, type("M", (), {"group": lambda self, n: "hub"})(), {}, {"values": {"motd": "x"}})
    check("web: server.properties can't be made in a proxy", False)
except w.ApiError as e:
    check("web: server.properties can't be made in a proxy", "velocity.toml" in e.msg and not (d / "server.properties").exists())

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
