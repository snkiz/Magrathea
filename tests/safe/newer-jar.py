#!/usr/bin/env python3
"""Checks the newer-jar check (#27) against made-up version lists. No network, nothing on the machine.

Safe to run anywhere:  python3 -I tests/safe/newer-jar.py
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as m  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


# Newest first, as the sites list them.
MOJANG = [("26.4-pre3", "snapshot"), ("1.21.11", "release"), ("1.21.11-rc1", "snapshot"), ("1.21.10", "release"),
          ("25w45a", "snapshot"), ("1.21.9", "release")]
PAPER_BUILDS = {"1.21.10": [{"id": 120, "channel": "STABLE"}, {"id": 130, "channel": "STABLE"},
                            {"id": 131, "channel": "ALPHA"}],
                "1.21.11": [{"id": 5, "channel": "ALPHA"}],
                "26.4-pre3": [{"id": 2, "channel": "ALPHA"}, {"id": 3, "channel": "ALPHA"}]}
FABRIC_LOADERS = [{"loader": {"version": "0.18.1-beta", "stable": False}}, {"loader": {"version": "0.18.0", "stable": True}},
                  {"loader": {"version": "0.17.3", "stable": True}}]


def fake_get(platform, route="", params=None):
    if platform == "mojang":
        return {"versions": [{"id": i, "type": t} for i, t in MOJANG]}
    if platform == "paper" and route == "":
        return {"versions": {"1.21": ["1.21.11", "1.21.10", "1.21.9"], "26.4": ["26.4-pre3"]}}
    if platform == "paper":
        return PAPER_BUILDS[route.split("/")[2]]
    if platform == "fabric" and route == "/game":
        return [{"version": i, "stable": t == "release"} for i, t in MOJANG]
    if platform == "fabric":
        return FABRIC_LOADERS
    raise AssertionError((platform, route))


m.api_get = fake_get

check("releases only by default", m.list_versions("vanilla") == ["1.21.11", "1.21.10", "1.21.9"])
check("experimental lists snapshots and pre-releases too", m.list_versions("vanilla", True)[:2] == ["26.4-pre3", "1.21.11"])
check("Paper: experimental adds its pre-releases", "26.4-pre3" in m.list_versions("paper", True)
      and "26.4-pre3" not in m.list_versions("paper"))

n = m.jar_news({"type": "vanilla", "mc": "1.21.10"})
check("vanilla on a release hears of the newest release, not the pre-release", n["newer_mc"] == "1.21.11")
n = m.jar_news({"type": "vanilla", "mc": "1.21.11"})
check("vanilla on the newest release: nothing newer", n["newer_mc"] == "")
n = m.jar_news({"type": "vanilla", "mc": "1.21.11-rc1"})
check("a server already testing hears of newer test versions", n["newer_mc"] == "26.4-pre3")
n = m.jar_news({"type": "vanilla", "mc": "1.20.1"})
check("a version the list doesn't have: no claim either way", n["newer_mc"] == "")

n = m.jar_news({"type": "paper", "mc": "1.21.10", "jar": "paper-1.21.10-120.jar"})
check("Paper: the build is read from an old download's name", n["build"] == "120")
check("Paper: a newer stable build is news, the test build is not", n["newer_build"] == "130")
check("Paper: 1.21.11 has only a test build so far, so it is not news yet", n["newer_mc"] == "")
PAPER_BUILDS["1.21.11"].append({"id": 9, "channel": "STABLE"})
check("Paper: once it has a stable build, it is", m.jar_news({"type": "paper", "mc": "1.21.10"})["newer_mc"] == "1.21.11")
n = m.jar_news({"type": "paper", "mc": "1.21.10", "build": "130", "jar": "paper-1.21.10-130.jar"})
check("Paper: on the newest stable build: nothing", n["newer_build"] == "")

n = m.jar_news({"type": "fabric", "mc": "1.21.10", "jar": "fabric-server-mc.1.21.10-loader.0.17.3-launcher.1.1.0.jar"})
check("Fabric: the loader is read from the name", n["build"] == "0.17.3")
check("Fabric: a newer stable loader is news, the beta is not", n["newer_build"] == "0.18.0")
check("an odd version in mcs.json is not sent anywhere", m.jar_news({"type": "paper", "mc": "1.21/../x"})["newer_mc"] == "")
check("nothing recorded: nothing claimed", m.jar_news({})["newer_mc"] == "" and m.jar_news({})["newer_build"] == "")

print(f"\nfailures: {failures}")
sys.exit(1 if failures else 0)
