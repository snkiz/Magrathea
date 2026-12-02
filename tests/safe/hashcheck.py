#!/usr/bin/env python3
"""Checks how mcsfetch records which hash each file passed, and notices a tracked jar that changed since (issue #37).
A pretend Modrinth and a pretend download: no network, and only a temporary folder is touched.

Safe to run anywhere:  python3 -I tests/safe/hashcheck.py
"""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402

failures = 0


def check(what: str, ok: bool) -> None:
    global failures
    failures += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def quiet(fn, *args):
    """Run fn with its printout captured; return (result, printout)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        r = fn(*args)
    return r, out.getvalue()


### A pretend download: writes the bytes it was given, and checks them the way the real one does
CONTENT: dict[str, bytes] = {}


def fake_download(url, dest_dir, filename, hashes):
    data = CONTENT[url]
    for algo, want in hashes.items():
        if hashlib.new(algo, data).hexdigest() != want:
            raise mf.McsError(f"{filename}: {algo} checksum mismatch, file discarded")
    dest_dir.mkdir(exist_ok=True)
    (dest_dir / filename).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


### The pretend Modrinth: only the lookup by sha1
FILES: dict[str, dict] = {}
asked: list[str] = []


def fake_api_get(platform, route="", params=None):
    asked.append(route)
    if route.startswith("/version_file/"):
        v = FILES.get(route.rsplit("/", 1)[1])
        if not v:
            raise mf.NotFound("HTTP 404")
        return v
    raise AssertionError(f"unexpected route {route}")


mf.download = fake_download
mf.api_get = fake_api_get
d = Path(tempfile.mkdtemp())
mods = d / "mods"
meta = {"type": "fabric", "mc": "1.21.11", "loader": "fabric", "mods": {}}


def planned(key, source, data, hashes, title):
    url = f"https://example.test/{key}"
    CONTENT[url] = data
    return {"source": source, "project": key, "slug": key, "title": title, "version_id": "V1", "version": "1.0",
            "file": f"{key}.jar", "url": url, "hashes": hashes, "explicit": True, "required_by": []}


class Plan:  # just what apply_plan reads from a Resolver
    def __init__(self, plan):
        self.plan, self.manual = plan, []


print("-- downloads record what they were checked against")
a_data, b_data, c_data = b"mod a", b"mod b", b"mod c"
rs = Plan({
    "modrinth:a": planned("a", "modrinth", a_data, {"sha512": hashlib.sha512(a_data).hexdigest(),
                                                    "sha1": hashlib.sha1(a_data).hexdigest()}, "Mod A"),
    "curseforge:b": planned("b", "curseforge", b_data, {"sha1": hashlib.sha1(b_data).hexdigest()}, "Mod B"),
    "curseforge:c": planned("c", "curseforge", c_data, {}, "Mod C"),
})
quiet(mf.apply_plan, d, meta, rs, False)
m = meta["mods"]
check("a Modrinth mod records the strongest hash it passed", m["modrinth:a"].get("checked") == "sha512")
check("a CurseForge mod with a sha1 records it", m["curseforge:b"].get("checked") == "sha1")
check("a CurseForge file with no published hash records nothing", "checked" not in m["curseforge:c"])

print("-- a bad download is still refused")
bad = Plan({"modrinth:x": planned("x", "modrinth", b"tampered", {"sha1": hashlib.sha1(b"real").hexdigest()}, "X")})
try:
    quiet(mf.apply_plan, d, meta, bad, False)
    check("a mismatch stops the download", False)
except mf.McsError:
    check("a mismatch stops the download", "modrinth:x" not in meta["mods"] and not (mods / "x.jar").exists())

print("-- looking again finds a jar that changed")
_, out = quiet(mf.recheck, d, meta)
check("nothing is flagged while the files are as saved", not any(x.get("changed") for x in m.values()) and out == "")
(mods / "b.jar").write_bytes(b"mod b, rebuilt by the operator")
n, out = quiet(mf.recheck, d, meta)
check("the changed jar is marked", n == 1 and m["curseforge:b"].get("changed") is True)
check("the warning is calm and says an update will replace it", "that is fine" in out and "replaced" in out)
check("the jar is left where it is", (mods / "b.jar").read_bytes() == b"mod b, rebuilt by the operator")
check("mcs.json on disk has the mark", json.loads((d / "mcs.json").read_text())["mods"]["curseforge:b"].get("changed"))

print("-- keeping the operator's version")
meta["mods"]["curseforge:b"]["keep"] = True
_, out = quiet(mf.recheck, d, meta)
check("the warning says it stays as it is", "stay as it is" in out)
(mods / "b.jar").write_bytes(b_data)
quiet(mf.recheck, d, meta)
check("putting the original back clears the mark", "changed" not in m["curseforge:b"])

print("-- mods recorded before this change")
old = b"old modrinth mod"
(mods / "old.jar").write_bytes(old)
meta["mods"]["modrinth:old"] = {"source": "modrinth", "project": "old", "slug": "old", "title": "Old", "version_id": "OV",
                                "version": "1", "file": "old.jar", "sha256": hashlib.sha256(old).hexdigest()}
FILES[hashlib.sha1(old).hexdigest()] = {"id": "OV", "project_id": "old"}
asked.clear()
quiet(mf.recheck, d, meta)
check("Modrinth is asked once, and it gets its mark", m["modrinth:old"].get("checked") == "sha1" and len(asked) == 1)
asked.clear()
quiet(mf.recheck, d, meta)
check("...and not asked again", asked == [])
check("an old CurseForge record is left unmarked, not asked", "checked" not in m["curseforge:c"])

print("-- the server jar")
meta.update({"jar": "server.jar", "jar_sha256": hashlib.sha256(b"server").hexdigest()})
(d / "server.jar").write_bytes(b"server")
quiet(mf.recheck, d, meta)
check("an unchanged server jar is not flagged", "jar_changed" not in meta)
(d / "server.jar").write_bytes(b"another server")
_, out = quiet(mf.recheck, d, meta)
check("a replaced server jar is flagged, calmly", meta.get("jar_changed") is True and "that is fine" in out)
check("checked_with picks the strongest", mf.checked_with({"sha1": "x", "sha512": "y"}) == "sha512"
      and mf.checked_with({}) == "")

sys.exit(1 if failures else 0)
