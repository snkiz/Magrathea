#!/usr/bin/env python3
"""Checks the "direct" sources: Geyser and Floodgate from GeyserMC's download service, ViaVersion and ViaBackwards from
the ViaVersion team's GitHub releases (and their Hangar test builds). Uses pretend answers and a pretend download: no
network, and only a temporary folder is touched.

Safe to run anywhere:  python3 -I tests/safe/direct-sources.py
"""
import contextlib
import hashlib
import io
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402

failures = 0
H1, H2, H3 = "a" * 64, "b" * 64, "c" * 64


def check(what: str, ok: bool) -> None:
    global failures
    failures += not ok
    print(("PASS  " if ok else "FAIL  ") + what)


def refused(fn, words: str) -> bool:
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            fn()
    except mf.McsError as e:
        return words in str(e)
    return False


### Pretend services, in the shapes they answered in on 2026-12-09
GEYSER = {"version": "2.12.2", "build": 1329, "channel": "default",
          "downloads": {"velocity": {"name": "Geyser-Velocity.jar", "sha256": H1},
                        "spigot": {"name": "Geyser-Spigot.jar", "sha256": H2},
                        "fabric": {"name": "Geyser-Fabric.jar", "sha256": H3}}}
FLOODGATE = {"version": "2.2.5", "build": 141, "channel": "default",
             "downloads": {"velocity": {"name": "floodgate-velocity.jar", "sha256": H1},
                           "spigot": {"name": "floodgate-spigot.jar", "sha256": H2}}}


def release(repo: str, tag: str, **over) -> dict:
    asset = {"name": f"{repo}-{tag}.jar", "digest": f"sha256:{H1}",
             "browser_download_url": f"https://github.com/ViaVersion/{repo}/releases/download/{tag}/{repo}-{tag}.jar"}
    asset.update(over)
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": [asset]}


def snapshot(repo: str, name: str, **over) -> dict:
    dl = {"downloadUrl": f"https://hangarcdn.papermc.io/plugins/ViaVersion/{repo}/versions/{name}/PAPER/{repo}-x.jar",
          "externalUrl": None, "fileInfo": {"name": f"{repo}-SNAPSHOT.jar", "sha256Hash": H2}}
    dl.update(over)
    return {"result": [{"name": name, "channel": {"name": "Snapshot"}, "downloads": {"PAPER": dl, "VELOCITY": dl}}]}


answers: dict[tuple[str, str], object] = {}
asked: list[tuple[str, str]] = []


def reset() -> None:
    answers.clear()
    answers[("geysermc", "/geyser/versions/latest/builds/latest")] = GEYSER
    answers[("geysermc", "/floodgate/versions/latest/builds/latest")] = FLOODGATE
    answers[("via-github", "/ViaVersion/releases/latest")] = release("ViaVersion", "5.12.3")
    answers[("via-github", "/ViaBackwards/releases/latest")] = release("ViaBackwards", "5.12.3")
    answers[("via-hangar", "/ViaVersion/versions")] = snapshot("ViaVersion", "5.12.4-SNAPSHOT+1147")
    answers[("via-hangar", "/ViaBackwards/versions")] = snapshot("ViaBackwards", "5.12.4-SNAPSHOT+683")


def fake_api_get(platform, route="", params=None):
    asked.append((platform, route))
    if (platform, route) in answers:
        return answers[(platform, route)]
    if platform == "modrinth":  # the update step asks Modrinth about jars it doesn't track: it knows none here
        raise mf.NotFound("HTTP 404")
    raise AssertionError(f"unexpected question {platform} {route}")


downloads: list[tuple[str, str, dict]] = []


def fake_download(url, dest_dir, filename, hashes):
    downloads.append((url, filename, hashes))
    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / filename).write_bytes(url.encode())
    return hashlib.sha256(url.encode()).hexdigest()


mf.api_get = fake_api_get
mf.download = fake_download
reset()

print("-- every new address is HTTPS and on the allowed list")
for platform in ("geysermc", "via-github", "via-hangar"):
    base = mf.PLATFORMS[platform]["base"]
    check(f"{platform}: {base} is allowed", not refused(lambda: mf.check_url(base), "refusing"))
for url in ("https://download.geysermc.org/v2/projects/geyser/versions/2.12.2/builds/1329/downloads/velocity",
            "https://github.com/ViaVersion/ViaVersion/releases/download/5.12.3/ViaVersion-5.12.3.jar",
            "https://hangarcdn.papermc.io/plugins/ViaVersion/ViaVersion/versions/x/PAPER/ViaVersion.jar"):
    check(f"download host allowed: {url.split('/')[2]}", not refused(lambda: mf.check_url(url), "refusing"))
check("plain http is still refused", refused(lambda: mf.check_url("http://download.geysermc.org/x"), "refusing"))
check("GitHub questions can only go to the ViaVersion team's repositories",
      mf.PLATFORMS["via-github"]["base"] == "https://api.github.com/repos/ViaVersion")

print("-- Geyser and Floodgate")
g = mf.geyser_file("geyser", "velocity")
check("the address is built from the version and build, on GeyserMC's own service",
      g["url"] == "https://download.geysermc.org/v2/projects/geyser/versions/2.12.2/builds/1329/downloads/velocity")
check("the published sha256 is what the download is checked against", g["hashes"] == {"sha256": H1})
check("version and build are both recorded", g["version_id"] == "2.12.2+b1329" and g["file"] == "Geyser-Velocity.jar")
answers[("geysermc", "/geyser/versions/latest/builds/latest")] = {**GEYSER, "downloads": {
    "velocity": {"name": "Geyser-Velocity.jar", "sha256": "not-a-hash"}}}
check("no usable sha256: refused", refused(lambda: mf.geyser_file("geyser", "velocity"), "no usable sha256"))
answers[("geysermc", "/geyser/versions/latest/builds/latest")] = {**GEYSER, "downloads": {
    "velocity": {"name": "Geyser-Velocity.jar"}}}
check("no sha256 at all: refused", refused(lambda: mf.geyser_file("geyser", "velocity"), "no usable sha256"))
reset()
check("a platform GeyserMC doesn't publish: refused", refused(lambda: mf.geyser_file("floodgate", "fabric"), "no fabric download"))
check("Paper gets GeyserMC's Spigot build", mf.direct_file("geyser", "paper", False)["file"] == "Geyser-Spigot.jar")
err = io.StringIO()
with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
    f = mf.direct_file("floodgate", "folia", False)
check("Folia gets it too, with a note that it is unchecked there", f["file"] == "floodgate-spigot.jar" and "Folia" in err.getvalue())

print("-- ViaVersion and ViaBackwards: GitHub releases")
v = mf.via_release("ViaVersion")
check("the newest release's jar, with GitHub's sha256",
      v["file"] == "ViaVersion-5.12.3.jar" and v["hashes"] == {"sha256": H1} and v["site"] == "GitHub")
answers[("via-github", "/ViaVersion/releases/latest")] = release(
    "ViaVersion", "5.12.3", browser_download_url="https://github.com/someone-else/ViaVersion/releases/download/5.12.3/ViaVersion-5.12.3.jar")
check("a link outside the team's repository: refused", refused(lambda: mf.via_release("ViaVersion"), "refusing"))
answers[("via-github", "/ViaVersion/releases/latest")] = release("ViaVersion", "5.12.3", digest=None)
check("no sha256 from GitHub: refused", refused(lambda: mf.via_release("ViaVersion"), "no sha256"))
answers[("via-github", "/ViaVersion/releases/latest")] = release("ViaVersion", "5.12.3", digest="sha1:abc")
check("only another kind of checksum: refused", refused(lambda: mf.via_release("ViaVersion"), "no sha256"))
answers[("via-github", "/ViaVersion/releases/latest")] = {**release("ViaVersion", "5.13.0"), "prerelease": True}
check("a release marked as a test build: refused", refused(lambda: mf.via_release("ViaVersion"), "test build"))
answers[("via-github", "/ViaVersion/releases/latest")] = {**release("ViaVersion", "5.12.3"), "assets": []}
check("no jar in the release: refused", refused(lambda: mf.via_release("ViaVersion"), "found 0"))
reset()

print("-- ViaVersion and ViaBackwards: Hangar test builds, only when allowed")
asked.clear()
check("test builds off: the GitHub release, and Hangar is not asked",
      mf.direct_file("viaversion", "velocity", False)["version_id"] == "5.12.3"
      and not any(p == "via-hangar" for p, _ in asked))
with contextlib.redirect_stderr(io.StringIO()):
    s = mf.direct_file("viaversion", "velocity", True)
check("test builds on: the newer Hangar snapshot", s["version_id"] == "5.12.4-SNAPSHOT+1147" and s["site"] == "Hangar")
answers[("via-github", "/ViaVersion/releases/latest")] = release("ViaVersion", "5.12.4")
check("test builds on, but a release has caught up: the release",
      mf.direct_file("viaversion", "paper", True)["version_id"] == "5.12.4")
reset()
answers[("via-hangar", "/ViaVersion/versions")] = snapshot(
    "ViaVersion", "5.12.4-SNAPSHOT+1", downloadUrl="https://hangarcdn.papermc.io/plugins/Someone/ViaVersion/x.jar")
check("a Hangar file outside the team's project: refused", refused(lambda: mf.via_snapshot("ViaVersion", "paper"), "refusing"))
answers[("via-hangar", "/ViaVersion/versions")] = snapshot("ViaVersion", "5.12.4-SNAPSHOT+1", downloadUrl=None,
                                                          externalUrl="https://example.com/via.jar")
check("an outside link instead of a Hangar file: refused", refused(lambda: mf.via_snapshot("ViaVersion", "paper"), "refusing"))
reset()

print("-- installing through MCSfetch add / update")
mf.INSTANCES = Path(tempfile.mkdtemp())


def make(name: str, kind: str, mc: str) -> Path:
    d = mf.INSTANCES / name
    d.mkdir(parents=True)
    mf.save_meta(d, {"type": kind, "mc": mc, "loader": kind, "mods": {}})
    return d


def run(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        rc = mf.main(list(args))
    return rc, out.getvalue()


p = make("proxy", "velocity", "3.5.0")
rc, out = run("add", "proxy", "direct:geyser", "direct:viaversion")
meta = mf.load_meta(p)
m = meta["mods"].get("direct:geyser", {})
check("Geyser and ViaVersion installed into plugins/", rc == 0 and (p / "plugins" / "Geyser-Velocity.jar").is_file()
      and (p / "plugins" / "ViaVersion-5.12.3.jar").is_file())
check("recorded as direct, with the site, version and checksum used",
      m.get("source") == "direct" and m.get("site") == "GeyserMC" and m.get("version_id") == "2.12.2+b1329"
      and m.get("checked") == "sha256" and len(m.get("sha256", "")) == 64)
check("each download was checked against the published sha256", all(h.get("sha256") for _, _, h in downloads))
rc, out = run("add", "proxy", "direct:protocollib")
check("a name that isn't a direct source: refused, nothing downloaded", rc == 1 and "no direct download" in out)

print("-- update: a new Geyser build")
answers[("geysermc", "/geyser/versions/latest/builds/latest")] = {**GEYSER, "build": 1330}
downloads.clear()
rc, out = run("update", "proxy", "--apply")
check("only Geyser is downloaded again", [f for _, f, _ in downloads] == ["Geyser-Velocity.jar"]
      and mf.load_meta(p)["mods"]["direct:geyser"]["version_id"] == "2.12.2+b1330")
reset()

print("-- update with test builds, then without")
downloads.clear()
rc, out = run("update", "proxy", "--apply", "--allow-beta")
check("test builds on: ViaVersion moves to the Hangar snapshot",
      mf.load_meta(p)["mods"]["direct:viaversion"]["version_id"] == "5.12.4-SNAPSHOT+1147")
downloads.clear()
rc, out = run("update", "proxy", "--apply")
check("test builds off again: it stays on the snapshot while the release is older (no step back)",
      not downloads and "staying on test build" in out
      and mf.load_meta(p)["mods"]["direct:viaversion"]["version_id"] == "5.12.4-SNAPSHOT+1147")
answers[("via-github", "/ViaVersion/releases/latest")] = release("ViaVersion", "5.12.4")
rc, out = run("update", "proxy", "--apply")
check("once the full release catches up, it moves to the release",
      mf.load_meta(p)["mods"]["direct:viaversion"]["version_id"] == "5.12.4"
      and mf.load_meta(p)["mods"]["direct:viaversion"]["site"] == "GitHub")
reset()

print("-- Fabric: what GeyserMC and GitHub don't publish comes from Modrinth")
make("fab", "fabric", "26.3")
calls: list[str] = []
real_add_modrinth = mf.Resolver.add_modrinth
mf.Resolver.add_modrinth = lambda self, ref, by, version_id=None, force=False: calls.append(ref)
rc, out = run("add", "fab", "direct:floodgate", "direct:viaversion", "-n")
check("Floodgate and ViaFabric are looked up on Modrinth instead (not a second ViaVersion jar)",
      calls == ["floodgate", "viafabric"] and "comes from Modrinth" in out)
calls.clear()
rc, out = run("add", "fab", "direct:geyser", "-n")
check("Geyser for Fabric comes from GeyserMC itself", not calls and "Geyser-Fabric.jar" in out)
mf.Resolver.add_modrinth = real_add_modrinth

print()
print("direct-sources:", "all passed" if not failures else f"{failures} failed")
sys.exit(1 if failures else 0)
