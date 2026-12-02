#!/usr/bin/env python3
"""Checks the new-release notice (#52) and its off switch without touching the network or the machine.

Safe to run anywhere:  python3 -I tests/safe/release-check.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()  # stands in for the data folder, so web.json is written here
os.environ["MCS_HOME"] = data.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsrelease as r  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def rel(tag, pre=False, draft=False):
    return {"tag_name": tag, "prerelease": pre, "draft": draft}


### Which release is worth a notice
check("the installed version file in the repo is read", r.installed_version() != "")
check("nothing newer: no notice", r.newer_release([rel("0.8", pre=True)], "0.8") == "")
check("on a pre-release: a newer pre-release counts", r.newer_release([rel("0.9", pre=True), rel("0.8", pre=True)], "0.8") == "0.9")
check("on a full release: a newer pre-release does not count", r.newer_release([rel("1.1", pre=True), rel("1.0")], "1.0") == "")
check("on a full release: a newer full release counts", r.newer_release([rel("1.2", pre=True), rel("1.1"), rel("1.0")], "1.0") == "1.1")
check("installed version not in the list: treated as a full release", r.newer_release([rel("2.0", pre=True)], "1.5") == "")
check("drafts never count", r.newer_release([rel("0.9", draft=True), rel("0.8")], "0.8") == "")
check("numbers compare as numbers, not text", r.newer_release([rel("0.10"), rel("0.9")], "0.9") == "0.10")
check("1.0 and 1 are the same version", r.newer_release([rel("1")], "1.0") == "")
check("odd tags are ignored", r.newer_release([rel("v9"), rel("9; rm -rf /"), rel("<b>9</b>"), {"tag_name": 9}, "x"], "0.8") == "")

### The notice itself, with a fake GitHub
r.installed_version = lambda: "0.8"
r.fetch_releases = lambda installed: [rel("0.9", pre=True), rel("0.8", pre=True)]


def wait_for_check():
    for _ in range(100):
        if not r._state["running"]:
            return
        time.sleep(0.01)


check("off switch: no notice and no check", r.notices(False) == [] and r._state["next"] == 0)
r.notices(True)
wait_for_check()
n = r.notices(True)
check("a newer release gives one info notice", len(n) == 1 and n[0]["level"] == "info")
check("the notice id carries the version, so the next release shows again", n and n[0]["id"] == "release:0.9")
check("the link is built from the tag, on github.com", n and n[0]["link"] == "https://github.com/snkiz/Magrathea/releases/tag/0.9")
check("the next check waits about a day", r._state["next"] - time.time() > r.CHECK_EVERY - 60)


def down(installed):
    raise OSError("offline")


r._state.update(next=0.0, newer="")
r.fetch_releases = down
r.notices(True)
wait_for_check()
check("GitHub down: no notice, no error", r.notices(True) == [])
check("GitHub down: tries again in a few hours, not a day", 0 < r._state["next"] - time.time() <= r.RETRY_AFTER)

### The off switch's setting on the web side
import mcsweb as w  # noqa: E402

w.CONF_DIR.mkdir(parents=True, exist_ok=True)
check("no settings file: the check is on", w.web_settings() == w.WEB_DEFAULTS and w.WEB_DEFAULTS["release_check"] is True)
w.WEB_SETTINGS.write_text("not json")
check("a broken settings file: defaults", w.web_settings() == w.WEB_DEFAULTS and w.WEB_DEFAULTS["release_check"] is True)
w.WEB_SETTINGS.write_text('{"release_check": "no"}')
check("a wrong type in the file is ignored", w.web_settings() == w.WEB_DEFAULTS and w.WEB_DEFAULTS["release_check"] is True)


class FakeServer:
    server_address = ("127.0.0.1", 8080)


class FakeHandler:
    server = FakeServer()


w.mf.curseforge_available = lambda: False
out = w.api_settings_set(FakeHandler(), None, {}, {"release_check": False})
check("turning it off is saved", out["release_check"] is False and json.loads(w.WEB_SETTINGS.read_text()) == {**w.WEB_DEFAULTS, "release_check": False})
for bad in ({"release_check": "false"}, {"release_check": 0}, {"listen": "0.0.0.0"}):
    try:
        w.api_settings_set(FakeHandler(), None, {}, bad)
        check(f"refused: {bad}", False)
    except w.ApiError as e:
        check(f"refused: {bad}", e.status == 400)
check("a refused change leaves the file alone", json.loads(w.WEB_SETTINGS.read_text()) == {**w.WEB_DEFAULTS, "release_check": False})

print(f"\nfailures: {failures}")
sys.exit(1 if failures else 0)
