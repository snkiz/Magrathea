#!/usr/bin/env python3
"""Checks MCSdelete's rules without systemd. Touches only a temporary folder.

systemctl and the remote-control file are faked; the real backup code makes and checks the final backup.
Safe to run anywhere:  python3 -I tests/safe/delete.py
"""
import builtins
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
HOME = Path(tempfile.mkdtemp())
os.environ["MCS_HOME"] = str(HOME)  # before the import: the tools read the data folder once
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsbackup as mb  # noqa: E402
import mcsdelete as md  # noqa: E402

passes = failures = 0


def check(name, ok):
    global passes, failures
    print(("PASS  " if ok else "FAIL  ") + name)
    passes += bool(ok)
    failures += not ok


### Fakes: systemctl answers, the remote-control list, and what the operator types
boot = {"answer": "disabled"}
remote = {}


def fake_sc(*args, timeout=60):
    out = boot["answer"] if args[0] == "is-enabled" else "inactive" if args[0] == "is-active" else ""
    return subprocess.CompletedProcess(args, 0, out + "\n", "")


mb._sc = fake_sc
md.mcsrcon.load = lambda: remote
md.os.geteuid = lambda: 1000  # the root check is tested on its own below


def run(argv, typed=""):
    """Runs MCSdelete with argv, typing `typed` at the prompt. Gives (exit code, what it printed)."""
    out = io.StringIO()
    real = builtins.input
    builtins.input = lambda prompt="": typed
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = md.main(argv)
    finally:
        builtins.input = real
    return rc, out.getvalue()


def make_server(name, backups=2, schedule=True):
    """A server folder with a world file, and some older backups of it."""
    d = HOME / "instance" / name
    (d / "world").mkdir(parents=True)
    (d / "world" / "level.dat").write_bytes(b"x" * 1000)
    (d / "server.properties").write_text("motd=hi\n")
    mb.BACKUPS.mkdir(parents=True, exist_ok=True)
    for i in range(backups):
        mb.make_archive(name)
        os.utime(mb.BACKUPS, None)
    if schedule:
        mb.set_config(name, {"time": "05:00"})
    return d


### Names and folders that are not servers
(HOME / "instance").mkdir(parents=True)
(HOME / "elsewhere").mkdir()
(HOME / "instance" / "linked").symlink_to(HOME / "elsewhere")
for label, name in {"dots": "..", "a path": "../elsewhere", "hidden": ".restore-tmp",
                    "a link": "linked", "missing": "nope", "empty": ""}.items():
    rc, said = run([name], typed=name)
    check(f"refused: {label}", rc != 0 and "Nothing was deleted" in said)
check("the linked-to folder is still there", (HOME / "elsewhere").is_dir())

### Settings only root can change
d = make_server("alpha")
boot["answer"] = "enabled"
rc, said = run(["alpha"], typed="alpha")
check("refused while it starts at boot", rc == 1 and "sudo systemctl disable MCS@alpha" in said and d.is_dir())
boot["answer"] = "disabled"
remote["alpha"] = ["rcon"]
rc, said = run(["alpha"], typed="alpha")
check("refused while remote control is allowed", rc == 1 and "sudo MCSrcon disable alpha rcon" in said and d.is_dir())
remote.clear()

### The confirmation
for label, typed in {"nothing typed": "", "wrong name": "alph", "other case": "ALPHA"}.items():
    rc, said = run(["alpha"], typed=typed)
    check(f"not confirmed ({label}): nothing changed", rc == 1 and d.is_dir() and len(mb.list_backups("alpha")) == 2)

### Step one
rc, said = run(["alpha"], typed="alpha")
kept = [p for p in md.deleted_folders() if p.name.startswith("alpha-")]
check("deleted: exit 0", rc == 0)
check("the server folder is gone", not d.exists())
check("no hidden leftovers in instance/", not any(p.name.startswith(".deleting") for p in (HOME / "instance").iterdir()))
check("its older backups are gone", mb.list_backups("alpha") == [])
check("one folder in backups/deleted", len(kept) == 1)
finals = list(kept[0].glob("alpha-*.tar.gz")) if kept else []
check("it holds one final backup", len(finals) == 1)
check("the final backup reads back whole", bool(finals) and mb.verify_archive("alpha", finals[0]) > 0)
check("the schedule went with it", kept and json.loads((kept[0] / "backup-settings.json").read_text())["config"]["time"] == "05:00")
check("it says how to get it back", "tar -xzf" in said)

### A new server with the same name starts fresh
d2 = make_server("alpha", backups=0, schedule=False)
check("a new alpha has no backups", mb.list_backups("alpha") == [])
check("a new alpha has the default schedule", mb.get_config("alpha")["time"] == mb.DEFAULTS["time"])
check("the old final backup is not pruned", (mb.prune("alpha", 1) == []) and finals[0].exists())

### Another server's backups are not touched
make_server("alpha-2", backups=1)
rc, _ = run(["alpha"], typed="alpha")
check("deleting alpha leaves alpha-2's backup", rc == 0 and len(mb.list_backups("alpha-2")) == 1)
check("the same name deleted twice gets two folders", len([p for p in md.deleted_folders() if re.fullmatch(r"alpha-\d{8}-\d{6}", p.name)]) == 2)

### Restore a deleted server (#77)
newest = [p for p in md.deleted_folders() if re.fullmatch(r"alpha-\d{8}-\d{6}", p.name)][-1]
rc, said = run(["restore", "../instance"])
check("restore refused: a path", rc == 1 and "Nothing was restored" in said)
rc, said = run(["restore", "alpha-20000101-000000"])
check("restore refused: missing", rc == 1 and "Nothing was restored" in said)
d3 = make_server("alpha", backups=0, schedule=False)
rc, said = run(["restore", newest.name])
check("restore refused while a server called alpha exists", rc == 1 and "exists now" in said and d3.is_dir())
md.shutil.rmtree(d3)
rc, said = run(["restore", newest.name])
check("restore refused while alpha-2 has its port", rc == 1 and "25565" in said and not (HOME / "instance" / "alpha").exists())
check("no unpacked leftovers after a refusal", not any(mb.STAGING.iterdir()) if mb.STAGING.is_dir() else True)
(HOME / "instance" / "alpha-2" / "server.properties").write_text("server-port=25570\n")
(HOME / "elsewhere" / "server.properties").write_text("server-port=25571\n")  # the "linked" folder above counts too
rc, said = run(["restore", newest.name])
check("restored: exit 0", rc == 0 and "is back" in said)
check("the world is back", (HOME / "instance" / "alpha" / "world" / "level.dat").read_bytes() == b"x" * 1000)
check("the final backup stays in backups/deleted", newest.is_dir() and len(list(newest.glob("alpha-*.tar.gz"))) == 1)
rc, said = run(["restore", newest.name])
check("a second restore is refused (alpha exists now)", rc == 1 and "exists now" in said)
md.shutil.rmtree(HOME / "instance" / "alpha")

### Step two
rc, said = run(["backups"])
check("backups lists the deleted folders", rc == 0 and kept[0].name in said)
for label, name in {"a path": "../instance", "not ours": "elsewhere", "missing": "alpha-20000101-000000"}.items():
    rc, said = run(["backups", name], typed=name)
    check(f"step two refused: {label}", rc == 1 and "Nothing was deleted" in said)
rc, _ = run(["backups", kept[0].name], typed="nope")
check("step two not confirmed: still there", rc == 1 and kept[0].is_dir())
rc, _ = run(["backups", kept[0].name], typed=kept[0].name)
check("step two confirmed: gone", rc == 0 and not kept[0].exists())

### A server called "backups"
make_server("backups", backups=0)
rc, said = run(["backups"])
check("'backups' alone lists, it does not delete the server", (HOME / "instance" / "backups").is_dir())
rc, said = run(["--server", "backups"], typed="backups")
check("--server backups deletes it", rc == 0 and not (HOME / "instance" / "backups").exists())

### Run as root: refused before anything is looked at
md.os.geteuid = lambda: 0
rc, said = run(["alpha-2"], typed="alpha-2")
check("refused as root", rc == 2 and (HOME / "instance" / "alpha-2").is_dir())

print(f"\npassed: {passes}  failed: {failures}")
sys.exit(1 if failures else 0)
