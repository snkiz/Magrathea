#!/usr/bin/env python3
"""Checks the mod check's #96 parts with made-up jars: a mod also carried inside another jar is warned about, and a jar
with labels for two loaders (ViaVersion has a Paper plugin.yml and a fabric.mod.json) is read with the label for the
server's own loader. Touches only a temporary folder.

Safe to run anywhere:  python3 -I tests/safe/modcheck-bundled.py
"""
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsmodcheck as c  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def jar(path: Path, files: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for k, v in files.items():
            z.writestr(k, v if isinstance(v, (str, bytes)) else json.dumps(v))


def inner(meta: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("fabric.mod.json", json.dumps(meta))
    return b.getvalue()


### The shapes of the real jars, from ViaVersion's and ViaFabric's own sources (the jars were not downloaded)
via_version = {"fabric.mod.json": {"id": "viaversion", "name": "ViaVersion", "version": "5.6.0", "depends": {"viafabric": ">=0.4.14"}},
               "plugin.yml": "name: ViaVersion\nversion: 5.6.0\nmain: com.viaversion.viaversion.ViaVersionPlugin\n"}
via_fabric = {"fabric.mod.json": {"id": "viafabric", "name": "ViaFabric", "version": "0.4.20", "depends": {"viaversion": ">=5.0.0"},
                                  "jars": [{"file": "META-INF/jars/viaversion.jar"}]},
              "META-INF/jars/viaversion.jar": inner({"id": "viaversion", "name": "ViaVersion", "version": "5.6.0"})}

root = Path(tempfile.mkdtemp())
fab = root / "fabric"
jar(fab / "mods" / "ViaVersion-5.6.0.jar", via_version)
jar(fab / "mods" / "ViaFabric-0.4.20.jar", via_fabric)
p = c.check(fab, "", "", "fabric")
b = [x for x in p if x["kind"] == "bundled"]
check("ViaVersion beside ViaFabric: warned about once", len(b) == 1 and b[0]["file"] == "ViaVersion-5.6.0.jar")
check("it is a warning, not 'will not start'", b and b[0]["level"] == "warn")
check("it names the jar that carries the other copy", b and b[0].get("carrier") == "ViaFabric-0.4.20.jar")
check("nothing else is flagged (ViaFabric is there, so ViaVersion's need is met)", len(p) == 1)

(fab / "mods" / "ViaVersion-5.6.0.jar").unlink()
check("ViaFabric alone: nothing to say", c.check(fab, "", "", "fabric") == [])

pap = root / "paper"
jar(pap / "plugins" / "ViaVersion-5.6.0.jar", via_version)
p = c.check(pap, "", "", "paper")
check("ViaVersion on Paper is read as a Paper plugin, with no 'needs ViaFabric'", p == [])
check("its Paper label is the one used", (c.read_jar(pap / "plugins" / "ViaVersion-5.6.0.jar", "paper") or {}).get("kind") == "paper")

alone = root / "alone"
jar(alone / "mods" / "ViaVersion-5.6.0.jar", via_version)
p = c.check(alone, "", "", "fabric")
check("ViaVersion alone on Fabric still says it needs ViaFabric", any(x["kind"] == "missing-dep" and x.get("dep") == "viafabric" for x in p))

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
