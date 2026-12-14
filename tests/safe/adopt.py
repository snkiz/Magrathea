#!/usr/bin/env python3
"""Checks how mcsfetch adopts jars put in by hand (issue #21), with a pretend Modrinth: no network, and only a
temporary folder is touched.

Safe to run anywhere:  python3 -I tests/safe/adopt.py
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


def jar(path: Path, mod_id: str, name: str, extra: str = "", contact: dict | None = None) -> str:
    """Write a small Fabric mod jar and return its sha1, the checksum the pretend Modrinth knows files by."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("fabric.mod.json", json.dumps({"id": mod_id, "name": name, "version": "1.0", "contact": contact or {}}))
        z.writestr("filler.txt", extra)  # different contents, so a different checksum
    return hashlib.sha1(path.read_bytes()).hexdigest()


### The pretend Modrinth: which files and projects it knows, and every route it was asked for
FILES: dict[str, dict] = {}
PROJECTS = {
    "AAAA": {"id": "AAAA", "slug": "lithium", "title": "Lithium"},
    "coolmod": {"id": "CCCC", "slug": "coolmod", "title": "Cool Mod"},
}
asked: list[str] = []
down = False


def fake_api_get(platform, route="", params=None):
    asked.append(route)
    if down:
        raise mf.McsError("cannot reach api.modrinth.com")
    if route.startswith("/version_file/"):
        v = FILES.get(route.rsplit("/", 1)[1])
        if not v:
            raise mf.NotFound("HTTP 404")
        return v
    if route.startswith("/project/"):
        p = PROJECTS.get(route.rsplit("/", 1)[1])
        if not p:
            raise mf.NotFound("HTTP 404")
        return p
    raise AssertionError(f"unexpected route {route}")


mf.api_get = fake_api_get
d = Path(tempfile.mkdtemp())
mods = d / "mods"
mods.mkdir()
meta = {"type": "fabric", "mc": "1.21.11", "loader": "fabric", "mods": {}}


def run() -> str:
    """adopt() once, with its printout captured."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        mf.adopt(d, meta)
    return out.getvalue()


print("-- a jar Modrinth recognises")
sha = jar(mods / "my-renamed-lithium.jar", "lithium", "Lithium")
FILES[sha] = {"id": "VER1", "project_id": "AAAA", "version_number": "0.21.4", "loaders": ["fabric", "quilt"]}
run()
rec = meta["mods"].get("modrinth:AAAA", {})
check("it is recorded under its Modrinth project", rec.get("title") == "Lithium" and rec.get("version_id") == "VER1")
check("the file name on disk is kept, not Modrinth's", rec.get("file") == "my-renamed-lithium.jar")
check("it is marked as put in by hand", rec.get("uploaded") is True)
check("found by its sha1, so it counts as hash-checked (#37)", rec.get("checked") == "sha1")
check("it counts as chosen, not as a dependency", rec.get("explicit") is True and rec.get("required_by") == [])
check("mcs.json on disk has it", "modrinth:AAAA" in json.loads((d / "mcs.json").read_text())["mods"])

print("-- jars it does not recognise")
jar(mods / "coolmod-rebuilt.jar", "coolmod", "Cool Mod")
jar(mods / "homemade.jar", "homemade", "Homemade", contact={
    "homepage": "https://example.com/homemade", "sources": "javascript:alert(1)", "issues": "https://x.test/a b",
    "email": "someone@example.com"})
sha_forge = jar(mods / "forge-thing.jar", "forgething", "Forge Thing")
FILES[sha_forge] = {"id": "VER2", "project_id": "AAAA", "version_number": "9", "loaders": ["forge"]}
sha_copy = jar(mods / "lithium-copy.jar", "lithium", "Lithium", "second copy")
FILES[sha_copy] = {"id": "VER3", "project_id": "AAAA", "version_number": "0.21.3", "loaders": ["fabric"]}
asked.clear()
jar(mods / "odd name!.jar", "odd", "Odd")
run()
u = meta.get("untracked", {})
check("a rebuilt copy of a known mod gets the calm note", "built or changed it yourself" in u.get("coolmod-rebuilt.jar", {}).get("note", ""))
check("an unknown jar is listed as not found", "Not found" in u.get("homemade.jar", {}).get("note", ""))
check("an unknown jar shows the homepage it names for itself",
      u.get("homemade.jar", {}).get("links") == {"homepage": "https://example.com/homemade"})
check("...but never a script link, a link with a space in it, or an email",
      "javascript" not in json.dumps(u) and "x.test" not in json.dumps(u) and "someone@" not in json.dumps(u))
check("a jar made for another loader is not tracked", "made for forge" in u.get("forge-thing.jar", {}).get("note", ""))
check("a second copy of a tracked mod is not tracked twice", "Another copy" in u.get("lithium-copy.jar", {}).get("note", ""))
check("a name remove/update can't handle is not tracked", "Rename it" in u.get("odd name!.jar", {}).get("note", ""))
check("...and nothing was asked about it", not any("odd" in r for r in asked))
check("the already tracked jar was not asked about again", sha not in " ".join(asked))
check("still only one mod tracked", list(meta["mods"]) == ["modrinth:AAAA"])

print("-- files that go away, and a site that is down")
(mods / "homemade.jar").unlink()
run()
check("a deleted jar drops off the untracked list", "homemade.jar" not in meta.get("untracked", {}))
down = True
jar(mods / "later.jar", "later", "Later")
out = run()
down = False
check("a site that is down is a warning, not a crash", "could not ask Modrinth" in out and "later.jar" in meta["untracked"])

print("-- another site can go in front of Modrinth")
asked.clear()
mf.IDENTIFY.insert(0, ("Elsewhere", lambda j, h, m: {"found": {"source": "elsewhere", "project": "E1", "slug": "later",
                                                                 "title": "Later", "version_id": "x", "version": "2"}}
                       if j.name == "later.jar" else {}))
run()
check("the first site that recognises a jar wins", meta["mods"].get("elsewhere:E1", {}).get("file") == "later.jar")
later_sha = hashlib.sha1((mods / "later.jar").read_bytes()).hexdigest()
check("...and Modrinth was not asked about it", not any(later_sha in r for r in asked))

print("-- a tracked mod whose own jar is gone, with another copy put in by hand")
(mods / "my-renamed-lithium.jar").unlink()
meta["mods"]["modrinth:AAAA"]["required_by"] = ["modrinth:XYZ"]
run()
rec = meta["mods"]["modrinth:AAAA"]
check("the record now points at the copy that is there, not at the missing file",
      rec["file"] == "lithium-copy.jar" and rec["version_id"] == "VER3" and "lithium-copy.jar" not in meta.get("untracked", {}))
check("...keeping who needs it", rec["required_by"] == ["modrinth:XYZ"])
check("still one Lithium, so removing it can't take the only copy by surprise",
      sum(1 for m in meta["mods"].values() if m["title"] == "Lithium") == 1)

print("-- adding a mod again when its record is there but its jar is not")
rs = mf.Resolver({"mc": "1.21.11", "loader": "fabric", "mods": {"modrinth:GONE": {"file": "gone.jar"},
                                                                  "modrinth:HERE": {"file": "lithium-copy.jar"}}},
                 False, dest=mods)
check("a record without its jar doesn't count as installed; one with it does",
      "modrinth:GONE" not in rs.installed and "modrinth:HERE" in rs.installed)

print("-- one jar, one record")
import types  # noqa: E402
mf.inst_dir = lambda name: d
(mods / "shared.jar").write_bytes(b"jar")
meta["mods"]["direct:floodgate"] = {"title": "Floodgate", "file": "shared.jar", "explicit": True, "required_by": []}
meta["mods"]["modrinth:FFFF"] = {"title": "Floodgate", "slug": "floodgate", "file": "shared.jar", "explicit": True,
                                 "required_by": []}
mf.save_meta(d, meta)
with contextlib.redirect_stdout(io.StringIO()):
    mf.cmd_remove(types.SimpleNamespace(instance="s", mod="direct:floodgate", prune=False, force=False, dry_run=False))
check("removing one of two records for the same jar keeps the jar", (mods / "shared.jar").is_file()
      and "modrinth:FFFF" in mf.load_meta(d)["mods"])
meta = mf.load_meta(d)
meta["mods"]["direct:floodgate"] = {"title": "Floodgate", "file": "shared.jar", "explicit": False,
                                    "required_by": ["modrinth:XYZ"]}
rs = mf.Resolver(meta, False, dest=mods)
rs.plan["modrinth:FFFF"] = {"source": "modrinth", "project": "FFFF", "slug": "floodgate", "title": "Floodgate",
                            "version_id": "V9", "version": "9", "file": "shared.jar", "url": "x", "hashes": {},
                            "explicit": True, "required_by": []}
mf.download = lambda url, dest, name, hashes: "abc"
with contextlib.redirect_stdout(io.StringIO()):
    mf.apply_plan(d, meta, rs, False)
check("a download onto a jar another record names leaves one record, keeping who needs it",
      "direct:floodgate" not in meta["mods"] and meta["mods"]["modrinth:FFFF"]["required_by"] == ["modrinth:XYZ"])

print("-- a mod switched off by hand (x.jar renamed to x.jar.disabled)")
(mods / "off.jar.disabled").write_bytes(b"jar")
meta = mf.load_meta(d)
meta["mods"]["modrinth:OFF"] = {"title": "Off", "file": "off.jar", "explicit": True, "required_by": []}
mf.save_meta(d, meta)
check("it is there: not missing, and not downloaded again",
      "modrinth:OFF" in mf.Resolver(meta, False, dest=mods).installed and mf.jar_here(mods, "off.jar"))
with contextlib.redirect_stdout(io.StringIO()):
    mf.cmd_remove(types.SimpleNamespace(instance="s", mod="modrinth:OFF", prune=False, force=False, dry_run=False))
check("removing it deletes the switched-off jar", not (mods / "off.jar.disabled").exists())

print("-- a server with no loader recorded")
meta_none: dict = {}
check("nothing is done and nothing is written", mf.adopt(d / "nowhere", meta_none) == 0 and meta_none == {})

sys.exit(1 if failures else 0)
