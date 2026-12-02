#!/usr/bin/env python3
"""Checks "MCSfetch needs" (issue #22): installing what one mod needs, as the site it came from lists it. Uses a
pretend Modrinth and a pretend download: no network, and only a temporary folder is touched.

Safe to run anywhere:  python3 -I tests/safe/needs.py
"""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402

failures = 0


def check(what: str, ok: bool) -> None:
    global failures
    failures += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def jar(path: Path, mod_id: str, extra: str = "") -> str:
    """Write a small Fabric mod jar and return its sha1, the checksum the pretend Modrinth knows files by."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("fabric.mod.json", json.dumps({"id": mod_id, "name": mod_id, "version": "1.0"}))
        z.writestr("filler.txt", extra)
    return hashlib.sha1(path.read_bytes()).hexdigest()


### The pretend Modrinth: "Needy" needs Cloth Config, and would like (optional) Mod Menu
PROJECTS = {
    "NEEDY": {"id": "NEEDY", "slug": "needy", "title": "Needy", "server_side": "required"},
    "CLOTH": {"id": "CLOTH", "slug": "cloth-config", "title": "Cloth Config API", "server_side": "optional"},
    "MENU": {"id": "MENU", "slug": "modmenu", "title": "Mod Menu", "server_side": "optional"},
}
VERSIONS = {
    "v-needy": {"id": "v-needy", "project_id": "NEEDY", "version_number": "1.0", "loaders": ["fabric"],
                "dependencies": [{"project_id": "CLOTH", "version_id": None, "dependency_type": "required"},
                                 {"project_id": "MENU", "version_id": None, "dependency_type": "optional"}]},
    "v-cloth": {"id": "v-cloth", "project_id": "CLOTH", "version_number": "15.0", "loaders": ["fabric"],
                "version_type": "release", "date_published": "2026-01-01", "dependencies": [],
                "files": [{"primary": True, "filename": "cloth-config-15.0.jar", "url": "https://cdn.modrinth.com/c.jar",
                           "hashes": {"sha1": "x", "sha512": "y"}}]},
}
FILES: dict[str, dict] = {}  # sha1 -> version
downloads: list[str] = []


def fake_api_get(platform, route="", params=None):
    if route.startswith("/version_file/"):
        v = FILES.get(route.rsplit("/", 1)[1])
        if not v:
            raise mf.NotFound("HTTP 404")
        return v
    if route.startswith("/project/") and route.endswith("/version"):
        return [VERSIONS["v-cloth"]] if route.split("/")[2] == "CLOTH" else []
    if route.startswith("/project/"):
        p = PROJECTS.get(route.rsplit("/", 1)[1])
        if not p:
            raise mf.NotFound("HTTP 404")
        return p
    if route.startswith("/version/"):
        return VERSIONS[route.rsplit("/", 1)[1]]
    raise AssertionError(f"unexpected route {route}")


def fake_download(url, dest_dir, filename, hashes):
    downloads.append(filename)
    (dest_dir / filename).write_bytes(b"pretend jar")
    return hashlib.sha256(b"pretend jar").hexdigest()


mf.api_get = fake_api_get
mf.download = fake_download
mf.INSTANCES = Path(tempfile.mkdtemp())
d = mf.INSTANCES / "test"
mods = d / "mods"
mods.mkdir(parents=True)
mf.save_meta(d, {"type": "fabric", "mc": "1.21.11", "loader": "fabric", "mods": {}})


def run(*args: str) -> tuple[int, str]:
    """MCSfetch needs, once, with its printout captured."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = mf.main(["needs", "test", *args])
    return rc, out.getvalue()


print("-- a jar put in by hand, which Modrinth knows")
FILES[jar(mods / "needy-1.0.jar", "needy")] = VERSIONS["v-needy"]
rc, out = run("needy-1.0.jar")
meta = mf.load_meta(d)
check("it is looked up and tracked first", "modrinth:NEEDY" in meta["mods"])
check("the required mod is installed", rc == 0 and downloads == ["cloth-config-15.0.jar"])
check("it is recorded as needed by the jar that asked", meta["mods"].get("modrinth:CLOTH", {}).get("required_by") == ["modrinth:NEEDY"])
check("an optional mod is left alone", "modrinth:MENU" not in meta["mods"])

print("-- run again: nothing is missing now")
downloads.clear()
rc, out = run("needy-1.0.jar")
check("nothing is downloaded, and it says so", rc == 0 and not downloads and "lists nothing else" in out)

print("-- the needed mod is tracked, but its file was deleted")
(mods / "cloth-config-15.0.jar").unlink()
rc, out = run("needy-1.0.jar")
check("it is downloaded again", rc == 0 and downloads == ["cloth-config-15.0.jar"])

print("-- a jar no site knows")
jar(mods / "homemade.jar", "homemade", "made by hand")
downloads.clear()
rc, out = run("homemade.jar")
check("it stops with a plain message that points at search", rc == 1 and "Search for the missing mod" in out and not downloads)

print("-- a mod from a site Magrathea can't ask yet (CurseForge until #80)")
meta = mf.load_meta(d)
meta["mods"]["curseforge:1"] = {"source": "curseforge", "project": "1", "slug": "cf", "title": "From CF", "version_id": "9",
                                "version": "1", "file": "from-cf.jar", "explicit": True, "required_by": []}
mf.save_meta(d, meta)
jar(mods / "from-cf.jar", "fromcf")
rc, out = run("from-cf.jar")
check("it stops with a plain message that points at search", rc == 1 and "can't look up" in out and not downloads)

print("-- names are not paths")
rc, out = run("../../etc/passwd")
check("a path is not tracked, so nothing happens", rc == 1 and not downloads)

print()
print("needs:", "all passed" if not failures else f"{failures} failed")
sys.exit(1 if failures else 0)
