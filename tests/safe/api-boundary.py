#!/usr/bin/env python3
"""Checks the API boundary in mcsfetch without touching the network or the machine.

Safe to run anywhere:  python3 -I tests/safe/api-boundary.py
"""
import email.message
import io
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as m  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def headers(**kw):
    h = email.message.Message()
    for k, v in kw.items():
        h[k.replace("_", "-")] = v
    return h


class Reply(io.BytesIO):
    def __init__(self, body=b'{"n": 1}', **kw):
        super().__init__(body)
        self.headers = headers(**kw)


class FakeNet:
    """Stands in for the network: records each request, hands back the queued replies."""

    def __init__(self):
        self.seen, self.queue = [], []

    def open(self, req, timeout=0):
        self.seen.append(req)
        item = self.queue.pop(0) if self.queue else Reply()
        if isinstance(item, Exception):
            raise item
        return item


net = m._opener = FakeNet()
slept = []
m.time.sleep = slept.append


def refused(fn, text):
    try:
        fn()
    except m.McsError as e:
        return text in str(e)
    return False


m.api_get("modrinth", "/search", {"query": "x"})
req = net.seen[-1]
check("User-Agent names the project and its address",
      req.get_header("User-agent") == m.UA and "github.com/snkiz/Magrathea" in m.UA)
check("address is the platform base plus the route", req.full_url == "https://api.modrinth.com/v2/search?query=x")
check("no API key sent to Modrinth", not req.has_header("X-api-key"))
check("a route cannot change the host", refused(lambda: m.api_get("modrinth", ".evil.example/x"), "bad API route"))

asked = []
m.broker_ask = lambda request: asked.append(request) or {"ok": True, "body": '{"data": []}'}
before = len(net.seen)
m.api_get("curseforge", "/mods/1")
m.api_get("curseforge", "/mods/1")
check("CurseForge requests go to the key broker", asked[0] == {"route": "/mods/1", "params": {}})
check("and this program sends nothing to CurseForge itself", len(net.seen) == before)
check("CurseForge answers are never cached", len(asked) == 2)

before = len(net.seen)
first = m.api_get("paper")
first["n"] = 99
second = m.api_get("paper")
check("Paper answers are reused for a while", len(net.seen) - before == 1)
check("changing an answer does not change the cached copy", second["n"] == 1)

m._cache.clear()
net.queue = [urllib.error.HTTPError("u", 429, "slow down", headers(Retry_After="7"), None), Reply()]
slept.clear()
check("a 429 is retried", m.api_get("modrinth", "/a") == {"n": 1})
check("and waits as long as the service asked", slept == [7.0])

net.queue = [urllib.error.HTTPError("u", 429, "slow down", headers(Retry_After="99999"), None), Reply()]
slept.clear()
m.api_get("modrinth", "/b")
check("but never longer than the limit", slept == [m.MAX_WAIT])

net.queue = [Reply(X_Ratelimit_Remaining="0", X_Ratelimit_Reset="5"), Reply()]
slept.clear()
m.api_get("modrinth", "/c")
m.api_get("modrinth", "/d")
check("no requests left: the next one waits", len(slept) == 1 and 4 < slept[0] <= 5)

handler = m._SafeRedirect()
start = urllib.request.Request("https://api.curseforge.com/v1/x", headers={"x-api-key": "test-key-not-real"})
other = handler.redirect_request(start, None, 302, "moved", headers(), "https://edge.forgecdn.net/y")
same = handler.redirect_request(start, None, 302, "moved", headers(), "https://api.curseforge.com/v1/y")
check("a redirect to another host drops the key", not other.has_header("X-api-key"))
check("a redirect on the same host keeps it", same.has_header("X-api-key"))
check("a redirect off the allowed list is refused", refused(
    lambda: handler.redirect_request(start, None, 302, "moved", headers(), "https://evil.example/y"), "allowed host"))

check("a Mojang list entry on another host is refused",
      refused(lambda: m.mojang_entry("https://evil.example/v1.json"), "unexpected address"))


def paper_pick(*builds):
    """The jar MCS would take if Paper listed these (number, channel) builds."""
    listed = [{"id": n, "channel": c, "downloads": {"server:default": {
        "name": f"paper-{n}.jar", "url": "u", "checksums": {"sha256": "s"}}}} for n, c in builds]
    m.fill_versions = lambda project: ["1.21"]
    m.mojang_java = lambda mc: 21
    m.api_get = lambda platform, route="", params=None: listed
    return m.resolve_jar("paper", "1.21")


got = paper_pick((9, "ALPHA"), (7, "STABLE"), (8, "STABLE"), (6, "STABLE"))
check("Paper: the newest stable build, not a newer test build", got["file"] == "paper-8.jar" and got["note"] == "")
got = paper_pick((4, "ALPHA"), (5, "BETA"))
check("Paper: with no stable build, the newest, and it says so", got["file"] == "paper-5.jar" and "BETA" in got["note"])
check("Paper: a version with no builds is a clear error", refused(paper_pick, "no builds"))


def fill_pick(kind, version, java_reply):
    """What MCS would take for Folia or Velocity: the same PaperMC service as Paper, with one stable build."""
    listed = [{"id": 3, "channel": "STABLE", "downloads": {"server:default": {
        "name": f"{kind}-3.jar", "url": "u", "checksums": {"sha256": "s"}}}}]
    m.fill_versions = lambda project: [version] if project == kind else []
    m.mojang_java = lambda mc: 21
    m.api_get = lambda platform, route="", params=None: listed if route.endswith("/builds") else java_reply
    return m.resolve_jar(kind, version)


got = fill_pick("folia", "1.21", {})
check("Folia: comes from PaperMC like Paper, Java from Mojang", got["file"] == "folia-3.jar" and got["java"] == 21)
got = fill_pick("velocity", "4.3.1", {"version": {"java": {"version": {"minimum": 25}}}})
check("Velocity: Java comes from PaperMC, not Mojang (its version is not Minecraft's)", got["java"] == 25)
got = fill_pick("velocity", "4.3.1", {"version": {"java": {"version": {"minimum": "25; rm -rf"}}}})
check("Velocity: a Java answer that is not a number is ignored", got["java"] is None)

print(f"\nfailures: {failures}")
sys.exit(1 if failures else 0)
