#!/usr/bin/env python3
"""MCSfetch - download server jars and mods/plugins for MCS instances.

Python 3 standard library only (nothing to pip install). Used by the MCSfetch
command line tool, and importable by the web front end.

  versions  list Minecraft versions a server type supports
  newer     is a newer Minecraft version or server build out? (changes nothing)
  jar       download a server jar into an instance, point service.conf at it
            and pick the Java version that Minecraft version needs
            (vanilla, paper, folia, fabric, or velocity for a proxy)
  proxy     make a new Velocity proxy: no EULA, world or server.properties
  search    search Modrinth / CurseForge
  add       install mods (or Paper plugins) plus their required dependencies
  list      show what MCSfetch installed in an instance
  update    check for newer versions of installed mods (--apply to install);
            jars put in by hand are adopted first
  adopt     start tracking jars that were put in by hand, if a site recognises them
  keep      leave a mod you changed yourself out of updates (or put it back with --off)
  needs     install what one mod needs, as the site it came from lists them
  remove    remove a mod (--prune also removes orphaned dependencies)

Safety: HTTPS only, downloads are limited to a short list of known hosts
(redirects included), every file is checked against the hash the API published
before it replaces anything, file names are sanitised, and writes are atomic.
mcs.json records which hash each file passed ("checked"), so the web page can show it, and
"update" reads every tracked jar again to notice one that has changed since.
"""
from __future__ import annotations

import argparse
import base64
import glob
import gzip
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcspaths  # noqa: E402  the install folders and version, from paths.conf and VERSION
import mcsmodcheck  # noqa: E402  reads what a jar says about itself (only its metadata, never its code)
import mcsrcon  # noqa: E402  reads server.properties the way Java does, and whether a proxy forwards logins

VERSION = mcspaths.VERSION
# Sent with every request so the services can tell who is calling and where to complain.
UA = f"Magrathea/{VERSION} (https://github.com/snkiz/Magrathea)"

LIB_DIR = Path(__file__).resolve().parent  # the program (root-owned): templates, web files
# The data folder (servers, backups, config) is separate from the program. It comes from paths.conf;
# an MCS_HOME environment variable overrides it (the tests use that). This tool runs as minecraft.
HOME = Path(os.environ.get("MCS_HOME") or mcspaths.MCS_HOME)
INSTANCES = HOME / "instance"

ALLOWED_HOSTS = {
    "piston-meta.mojang.com", "piston-data.mojang.com",
    "fill.papermc.io", "fill-data.papermc.io",
    "meta.fabricmc.net", "maven.fabricmc.net",
    "api.modrinth.com", "cdn.modrinth.com",
    "api.curseforge.com", "edge.forgecdn.net", "mediafilez.forgecdn.net",
    "api.mojang.com",
    # player faces (#54): the profile names the skin, the skin picture is on Mojang's texture host
    "sessionserver.mojang.com", "textures.minecraft.net",
    # Geyser and Floodgate from GeyserMC's own download service (the jar comes from the same host)
    "download.geysermc.org",
    # ViaVersion and ViaBackwards: GitHub releases (the API, the release link, and the file host it sends you on to)
    "api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
    # ...and their test builds on Hangar, PaperMC's plugin site
    "hangar.papermc.io", "hangarcdn.papermc.io",
}
MAX_DOWNLOAD = 2 << 30  # 2 GiB

# Every API MCS asks questions of. All requests go through api_get(), so the rules for talking to
# each one live here. "cache" is how many seconds an answer may be reused; 0 means ask every time.
PLATFORMS = {
    "mojang": {"base": "https://piston-meta.mojang.com", "cache": 0},
    "mojang-profile": {"base": "https://api.mojang.com", "cache": 0},
    # 0 here because player_skin() keeps its own answers (the picture too) for SKIN_CACHE seconds
    "mojang-session": {"base": "https://sessionserver.mojang.com", "cache": 0},
    "paper": {"base": "https://fill.papermc.io/v3/projects/paper", "cache": 300},
    "folia": {"base": "https://fill.papermc.io/v3/projects/folia", "cache": 300},
    "velocity": {"base": "https://fill.papermc.io/v3/projects/velocity", "cache": 300},
    "fabric": {"base": "https://meta.fabricmc.net/v2/versions", "cache": 0},
    "modrinth": {"base": "https://api.modrinth.com/v2", "cache": 0},
    # CurseForge's API terms (3.1e) forbid saving or caching anything from it. Leave this at 0.
    "curseforge": {"base": "https://api.curseforge.com/v1", "cache": 0},
    # The "direct" sources: each maker's own download service, for the few add-ons Magrathea sets up itself.
    "geysermc": {"base": "https://download.geysermc.org/v2/projects", "cache": 300},
    # Only the ViaVersion team's repositories: the base ends at their account. GitHub allows 60 questions an hour
    # without a key, so answers are reused for 5 minutes.
    "via-github": {"base": "https://api.github.com/repos/ViaVersion", "cache": 300},
    "via-hangar": {"base": "https://hangar.papermc.io/api/v1/projects", "cache": 300},
}
MOJANG_MANIFEST = "/mc/game/version_manifest_v2.json"
MAX_WAIT = 60  # longest pause, in seconds, when a service says to slow down
BROKER_SOCKET = "/run/MCScred.sock"  # CurseForge requests are made by the key broker, mcscred.py
CF_GAME_MINECRAFT = 432
CF_CLASS_MODS = 6
CF_LOADERS = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
# Modrinth loader tags to accept for each instance loader.
MR_LOADERS = {
    "fabric": ["fabric"], "quilt": ["quilt", "fabric"],
    "forge": ["forge"], "neoforge": ["neoforge"],
    "paper": ["paper", "spigot", "bukkit"],
    # Folia runs only the plugins that say they support it: most Paper plugins break on it.
    "folia": ["folia"],
    "velocity": ["velocity"],  # proxy plugins: also in plugins/, but not Paper's kind
}
JAR_TYPES = ("vanilla", "paper", "folia", "fabric", "velocity")
FILL_TYPES = ("paper", "folia", "velocity")  # what PaperMC's download service (Fill) publishes
FILL_NAMES = {"paper": "Paper", "folia": "Folia", "velocity": "Velocity"}
PLUGIN_TYPES = ("paper", "folia", "velocity")  # their add-ons go in plugins/, not mods/
# Velocity is a proxy: players connect to it and it passes them on to game servers. It has no world, no EULA and no
# server.properties; its own settings are in velocity.toml. A folder is a proxy or a game server from the start.
PROXY = "velocity"
NAME_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")


class McsError(Exception):
    pass


class Manual(McsError):
    """A file the author does not allow third-party tools to download."""


class NotFound(McsError):
    """The service answered, and said it has no such thing (HTTP 404)."""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def check_url(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS:
        raise McsError(f"refusing to contact {u.hostname or url!r} (not on the allowed host list)")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        # an API key is only for the host it was meant for: do not carry it to another one
        if new and urllib.parse.urlparse(newurl).hostname != urllib.parse.urlparse(req.full_url).hostname:
            new.remove_header("X-api-key")
        return new


_opener = urllib.request.build_opener(_SafeRedirect)
_cache: dict[str, tuple[float, bytes]] = {}  # in memory only: gone when the program stops
_wait_until: dict[str, float] = {}


def broker_ask(request: dict) -> dict:
    """Send one request to the key broker and return its reply."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(240)  # the broker may be waiting because CurseForge said to slow down
            s.connect(BROKER_SOCKET)
            # "claimed" is only a hint for the log; the broker finds out who is calling by itself
            s.sendall(json.dumps({**request, "claimed": Path(sys.argv[0]).name}).encode() + b"\n")
            with s.makefile("rb") as f:
                reply = json.loads(f.read())
    except (AttributeError, OSError, ValueError) as e:
        raise McsError(f"CurseForge is not available: the MCS key broker did not answer ({e})") from None
    if not reply.get("ok"):
        raise McsError(reply.get("error") or "the MCS key broker refused the request")
    return reply


def curseforge_available() -> bool:
    try:
        return bool(broker_ask({"status": True}).get("available"))
    except McsError:
        return False


def _seconds(value, default: float) -> float:
    """A wait time from a response header, kept between 0 and MAX_WAIT."""
    try:
        return min(max(float(value), 0), MAX_WAIT)
    except (TypeError, ValueError):
        return default


def _fetch(platform: str, url: str, headers: dict) -> bytes:
    last = None
    for attempt in range(3):
        pause = _wait_until.get(platform, 0) - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        req = urllib.request.Request(
            url, headers={"User-Agent": UA, "Accept": "application/json", **headers})
        try:
            with _opener.open(req, timeout=30) as r:
                if r.headers.get("X-Ratelimit-Remaining") == "0":  # used up: hold the next request
                    _wait_until[platform] = time.monotonic() + _seconds(r.headers.get("X-Ratelimit-Reset"), 1)
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                told = e.headers.get("Retry-After") or e.headers.get("X-Ratelimit-Reset")
                time.sleep(_seconds(told, 2 * (attempt + 1)))
                continue
            if e.code == 404:
                raise NotFound(f"HTTP 404 from {url.split('?')[0]}") from None
            raise McsError(f"HTTP {e.code} from {url.split('?')[0]}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(1)
    raise McsError(f"cannot reach {url.split('?')[0]}: {last}")


def api_get(platform: str, route: str = "", params: dict | None = None):
    """The one way MCS asks an API something. Callers name the platform and the path under it,
    never a whole address, so a key can only be sent to the service it belongs to.
    CurseForge needs a key, so those requests are handed to the key broker."""
    rules = PLATFORMS[platform]
    if route and not route.startswith("/"):
        raise McsError(f"bad API route {route!r}")
    if platform == "curseforge":  # this program never holds the key, and nothing is cached
        return json.loads(broker_ask({"route": route, "params": params or {}})["body"])
    url = rules["base"] + route
    if params:
        url += "?" + urllib.parse.urlencode(params)
    check_url(url)
    hit = _cache.get(url)
    if rules["cache"] and hit and time.monotonic() - hit[0] < rules["cache"]:
        return json.loads(hit[1])
    body = _fetch(platform, url, {})
    data = json.loads(body)
    if rules["cache"]:
        _cache[url] = (time.monotonic(), body)
    return data


def safe_name(name: str) -> str:
    name = os.path.basename(name)
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._+()\[\]' -]*\.jar", name):
        raise McsError(f"unsafe file name {name!r}")
    return name


def _discard(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def checked_with(hashes: dict) -> str:
    """The strongest of the published hashes a download was compared with, for mcs.json. "" when there were none."""
    return next((a for a in ("sha512", "sha256", "sha1") if a in hashes), "")


def download(url: str, dest_dir: Path, filename: str, hashes: dict) -> str:
    """Download to dest_dir/filename, verifying `hashes` ({algo: hex}).
    Returns the sha256. The old file is only replaced after the hash checks."""
    check_url(url)
    name = safe_name(filename)
    if not dest_dir.is_dir():
        dest_dir.mkdir(parents=True)
        os.chmod(dest_dir, 0o2770)  # group-writable + setgid, like the rest of an instance
    digests = {a: hashlib.new(a) for a in set(hashes) | {"sha256"}}
    fd, tmp = tempfile.mkstemp(prefix=".mcs-", suffix=".part", dir=dest_dir)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with os.fdopen(fd, "wb") as out, _opener.open(req, timeout=60) as r:
            total = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise McsError(f"{name}: download is larger than {MAX_DOWNLOAD >> 20} MiB, aborting")
                for d in digests.values():
                    d.update(chunk)
                out.write(chunk)
        for algo, want in hashes.items():
            if digests[algo].hexdigest() != want.lower():
                raise McsError(f"{name}: {algo} checksum mismatch, file discarded")
        os.chmod(tmp, 0o660)
        os.replace(tmp, dest_dir / name)
    except urllib.error.HTTPError as e:
        _discard(tmp)
        raise McsError(f"{name}: download failed, HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        _discard(tmp)
        raise McsError(f"{name}: download failed: {e}") from None
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return digests["sha256"].hexdigest()


def write_atomic(path: Path, text: str, mode: int | None = None) -> None:
    """Replace a file in one step, keeping its permissions (or giving it `mode`: 0o600 for a file holding a secret,
    set before the new file takes the old one's place)."""
    fd, tmp = tempfile.mkstemp(prefix=".mcs-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        try:
            os.chmod(tmp, mode if mode is not None else path.stat().st_mode & 0o7777)
        except FileNotFoundError:
            os.chmod(tmp, 0o660)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


# --------------------------------------------------------------------------
# Instances, service.conf, metadata
# --------------------------------------------------------------------------
def inst_dir(name: str) -> Path:
    if not NAME_RE.match(name):
        raise McsError(f"invalid instance name {name!r}")
    d = INSTANCES / name
    if not d.is_dir():
        raise McsError(f"no instance called {name!r} in {INSTANCES} (create it with MCScreate)")
    return d


def load_meta(d: Path) -> dict:
    p = d / "mcs.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            raise McsError(f"{p} is not valid JSON") from None
    return {}


def save_meta(d: Path, meta: dict) -> None:
    write_atomic(d / "mcs.json", json.dumps(meta, indent=2, sort_keys=True) + "\n")


MC_VERSION_RE = re.compile(r"[0-9][A-Za-z0-9._-]{0,30}")  # what a version recorded in mcs.json may look like
_NBT_FIXED = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}  # level.dat tag types of a set size
_NBT_ARRAY = {7: 1, 11: 4, 12: 8}                  # tag types that are a count, then that many items


def _nbt_string(buf: bytes, path: tuple[str, ...]) -> str:
    """The text at `path` in a level.dat (NBT) buffer, "" if there is none. ValueError if it is malformed."""
    pos = 0

    def take(n: int) -> bytes:
        nonlocal pos
        if pos + n > len(buf):
            raise ValueError("cut short")
        pos += n
        return buf[pos - n:pos]

    def num(n: int) -> int:
        return int.from_bytes(take(n), "big")

    def skip(tag: int, depth: int) -> None:
        if depth > 64:
            raise ValueError("nested too deeply")
        if tag in _NBT_FIXED:
            take(_NBT_FIXED[tag])
        elif tag in _NBT_ARRAY:
            take(num(4) * _NBT_ARRAY[tag])
        elif tag == 8:
            take(num(2))
        elif tag == 9:  # a list: every item uses at least one byte or raises, so a false count cannot spin
            item, count = num(1), num(4)
            for _ in range(count):
                skip(item, depth + 1)
        elif tag == 10:
            while inner := num(1):
                take(num(2))
                skip(inner, depth + 1)
        else:
            raise ValueError("unknown tag")

    if num(1) != 10:
        return ""
    take(num(2))
    for i, want in enumerate(path):
        kind = 8 if i == len(path) - 1 else 10
        while True:
            tag = num(1)
            if not tag:
                return ""
            name = take(num(2))
            if tag == kind and name == want.encode():
                break
            skip(tag, 1)
    return take(num(2)).decode("utf-8", "replace")


def world_version(d: Path) -> str:
    """The Minecraft version that last saved this server's world, "" if it does not say (before 1.9) or
    cannot be read. The files belong to the server and its mods: treat the answer as a suggestion."""
    try:
        p = d / level_name(d) / "level.dat"
        if not p.is_file() or not p.resolve().is_relative_to(d.resolve()):
            return ""
        with gzip.open(p, "rb") as g:
            found = _nbt_string(g.read(16 << 20), ("Data", "Version", "Name"))
    except (OSError, EOFError, ValueError, zlib.error):
        return ""
    return found if MC_VERSION_RE.fullmatch(found) else ""


def jar_identity(path: Path) -> tuple[str, str]:
    """(type, Minecraft version) of a server jar MCS recognises, else ("", ""). Nothing in it is run."""
    def small(z: zipfile.ZipFile, member: str) -> str:
        if z.getinfo(member).file_size > 65536:
            raise ValueError("too big")
        return z.read(member).decode("utf-8", "replace")

    try:
        with zipfile.ZipFile(path) as z:
            main_class = re.search(r"^Main-Class:\s*(\S+)", small(z, "META-INF/MANIFEST.MF"), re.M)
            cls = main_class.group(1) if main_class else ""
            if cls == "net.fabricmc.installer.ServerLauncher":
                found = re.search(r"^game-version=(\S+)", small(z, "install.properties"), re.M)
                kind, mc = "fabric", found.group(1) if found else ""
            elif cls in ("net.minecraft.bundler.Main", "net.minecraft.server.Main"):
                kind, mc = "vanilla", str(json.loads(small(z, "version.json")).get("id", ""))
            else:
                return "", ""
    except (OSError, KeyError, ValueError, AttributeError, zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError):
        return "", ""
    return kind, mc if MC_VERSION_RE.fullmatch(mc) else ""


def detect(d: Path, configured: str = "") -> dict:
    """For a server with no record in mcs.json: what its files suggest it runs. Only reads.
    `configured` is the jar service.conf names. Without one, the jars in the folder must agree."""
    jars = sorted(p for p in d.glob("*.jar") if p.is_file())
    pick = [p for p in jars if p.name == configured] or jars[:10]
    seen = {x for x in (jar_identity(p) for p in pick) if x[0]}
    kind, mc = seen.pop() if len(seen) == 1 else ("", "")
    world = world_version(d)
    return {"type": kind, "mc": mc or world, "mc_from": "the server jar" if mc else "your world" if world else "",
            "world_mc": world, "has_jar": bool(jars)}


def set_conf(path: Path, key: str, value: str) -> None:
    """Set KEY=value in a systemd EnvironmentFile, replacing the first
    uncommented KEY= line or appending one."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    write_atomic(path, "\n".join(lines) + "\n")


# A proxy only passes packets along, so it needs far less memory than a game server. Sized for 120 players (six
# game servers at the stock max-players=20). PaperMC's rule is about 512 MB per 500 players plus 1 GB of room,
# so 1 GB covers that with plenty to spare. The flags are the ones PaperMC recommends for Velocity
# (https://docs.papermc.io/velocity/tuning/), plus the same safety net as the game server's (IgnoreUnrecognized...).
# The heap is grabbed in full at start (-Xms equal to -Xmx, and AlwaysPreTouch), so it never has to grow mid-game.
PROXY_RAM = "-Xmx1G -Xms1G"
PROXY_ARGS = ("-XX:+IgnoreUnrecognizedVMOptions -XX:+UseG1GC -XX:G1HeapRegionSize=4M -XX:+UnlockExperimentalVMOptions "
              "-XX:+ParallelRefProcEnabled -XX:+AlwaysPreTouch -XX:MaxInlineLevel=15")


def ensure_conf(d: Path, proxy: bool = False) -> Path:
    """Make service.conf from the template if there is none. A new proxy gets the proxy's memory and flags."""
    conf = d / "service.conf"
    if not conf.exists():
        write_atomic(conf, (LIB_DIR / "service.conf").read_text(encoding="utf-8"))
        if proxy:
            set_conf(conf, "RAM", PROXY_RAM)
            set_conf(conf, "ARGS", PROXY_ARGS)
    return conf


# --------------------------------------------------------------------------
# Velocity (a proxy): made as one from the start, and its port lives in velocity.toml
# --------------------------------------------------------------------------
VELOCITY_TOML = "velocity.toml"
# The line in velocity.toml that says where players connect, such as:  bind = "0.0.0.0:25565"
BIND_RE = re.compile(r'^(bind\s*=\s*"[^"\n]*:)(\d{1,5})(")', re.M)


def is_proxy(meta: dict) -> bool:
    return meta.get("type") == PROXY


def same_kind(name: str, meta: dict, kind: str) -> None:
    """A folder stays what it was made as. A game server's world and a proxy's settings don't mix."""
    if kind == PROXY and not is_proxy(meta):
        raise McsError(f"{name} is a game server. Velocity needs a folder of its own: make a new server and "
                       "choose Velocity proxy (on the web page), or run MCScreate --proxy.")
    if kind != PROXY and is_proxy(meta):
        raise McsError(f"{name} is a Velocity proxy. A game server needs a folder of its own: make a new server.")


PROXY_PORT = 25565  # Minecraft's own port: what players reach without typing one. The proxy is the door.


def door_note(port: int, skip: str | None = None) -> str:
    """If a game server already uses the proxy's port: what to do about it, else ""."""
    other = used_ports(skip).get(port)
    if not other:
        return ""
    return (f"port {port} is used by {other!r}, so the proxy can't start until one of them moves. The proxy is the "
            f"door players knock on: usually it keeps {port}, and {other} moves to another port (its server-port "
            f"setting; {suggest_port()} is free) and goes behind the proxy.")


def make_proxy(name: str, port: int = PROXY_PORT) -> tuple[Path, str]:
    """A new, empty Velocity server: its folder, service.conf and a note in mcs.json that it is a proxy.
    No EULA, no world and no server.properties: Velocity has none. The port waits in mcs.json until the jar is
    downloaded, which writes velocity.toml. A port already in use is allowed (warn, don't block): the second
    value says which server to move."""
    if not NAME_RE.match(name or ""):
        raise McsError("names may only use letters, numbers, dot, underscore and dash")
    d = INSTANCES / name
    if d.exists():
        raise McsError(f"{name} already exists")
    if not 1024 <= port <= 65535:
        raise McsError("the port must be between 1024 and 65535")
    note = door_note(port)
    INSTANCES.mkdir(parents=True, exist_ok=True)
    d.mkdir()
    os.chmod(d, 0o2770)
    ensure_conf(d, proxy=True)
    save_meta(d, {"type": PROXY, "port": port})
    return d, note


def write_velocity_toml(d: Path, jar: Path, port: int) -> bool:
    """Give a new proxy its velocity.toml before the first start: Velocity's own default file, read from inside the
    jar (nothing in it is run), with only the port changed. Velocity would write the same file itself, but on port
    25565, which a game server here may already use. Returns False if the jar has no such file."""
    try:
        with zipfile.ZipFile(jar) as z:
            if z.getinfo("default-velocity.toml").file_size > 262144:
                raise ValueError("too big")
            text = z.read("default-velocity.toml").decode("utf-8")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError):
        return False
    text, found = BIND_RE.subn(lambda m: f"{m.group(1)}{port}{m.group(3)}", text, count=1)
    if not found:
        return False
    write_atomic(d / VELOCITY_TOML, text)
    return True


def game_port(d: Path) -> int | None:
    """The port players connect to: server-port for a game server, bind in velocity.toml for a proxy."""
    try:
        meta = load_meta(d)
    except McsError:
        meta = {}
    if is_proxy(meta):
        toml = d / VELOCITY_TOML
        if toml.is_file():
            found = BIND_RE.search(toml.read_text(encoding="utf-8", errors="replace"))
            return int(found.group(2)) if found else None
        pending = meta.get("port")
        return pending if isinstance(pending, int) else None
    v = read_prop(d, "server-port", "25565")
    return int(v) if v.isdigit() else None


def find_java(major: int) -> str | None:
    for pat in (f"/usr/lib/jvm/java-{major}-openjdk-*", f"/usr/lib/jvm/jdk-{major}*",
                f"/usr/lib/jvm/temurin-{major}*"):
        for p in sorted(glob.glob(pat)):
            if os.access(os.path.join(p, "bin", "java"), os.X_OK):
                return p
    return None


# --------------------------------------------------------------------------
# Server jars
# --------------------------------------------------------------------------
def mojang_manifest() -> dict:
    return api_get("mojang", MOJANG_MANIFEST)


def mojang_entry(url: str) -> dict:
    """The manifest lists a full address for each version; accept only ones on the same host."""
    base = PLATFORMS["mojang"]["base"]
    if not url.startswith(base + "/"):
        raise McsError(f"unexpected address in Mojang's version list: {url!r}")
    return api_get("mojang", url[len(base):])


def mojang_java(mc: str) -> int | None:
    entry = next((v for v in mojang_manifest()["versions"] if v["id"] == mc), None)
    if not entry:
        return None
    return (mojang_entry(entry["url"]).get("javaVersion") or {}).get("majorVersion")


def is_release(v: str) -> bool:
    return re.fullmatch(r"\d+(\.\d+)*", v) is not None


def fill_java(version: str) -> int | None:
    """The oldest Java a Velocity version runs on, as PaperMC lists it."""
    info = api_get(PROXY, f"/versions/{urllib.parse.quote(version)}")
    found = (((info.get("version") or {}).get("java") or {}).get("version") or {}).get("minimum")
    return found if isinstance(found, int) and not isinstance(found, bool) else None


def fill_versions(project: str) -> list[str]:
    """Every version PaperMC lists for paper, folia or velocity, newest first (test builds included)."""
    out: list[str] = []
    for group in api_get(project)["versions"].values():
        out.extend(group)
    return out


def list_versions(kind: str, experimental: bool = False) -> list[str]:
    """Minecraft versions for a server type, newest first. Releases only, unless experimental: then snapshots and
    pre-releases too. Those are for test servers: ViaVersion and most mods only catch up after a full release."""
    if kind == "vanilla":
        return [v["id"] for v in mojang_manifest()["versions"]
                if v["type"] == "release" or (experimental and v["type"] == "snapshot")]
    if kind in FILL_TYPES:  # "4.3.1-SNAPSHOT" and "1.21.11-pre1" are test builds: left out unless experimental
        return [v for v in fill_versions(kind) if experimental or is_release(v)]
    if kind == "fabric":
        return [g["version"] for g in api_get("fabric", "/game") if experimental or g["stable"]]
    raise McsError(f"unknown server type {kind!r}")


def fill_build(project: str, mc: str, experimental: bool = False) -> dict:
    """The newest stable build of a Paper, Folia or Velocity version. A test build only when there is no stable one,
    or experimental."""
    builds = api_get(project, f"/versions/{urllib.parse.quote(mc)}/builds")
    if not builds:
        raise McsError(f"{FILL_NAMES[project]} has no builds for {mc!r}")
    # (Not "builds/latest": that is the newest of any channel.)
    stable = [x for x in builds if x.get("channel") == "STABLE"]
    return max(builds if experimental or not stable else stable, key=lambda x: x["id"])


def fabric_loader(mc: str, experimental: bool = False) -> str:
    """Fabric's newest stable loader for a version (any loader, when experimental)."""
    loaders = api_get("fabric", f"/loader/{urllib.parse.quote(mc)}")
    if not loaders:
        raise McsError(f"Fabric does not support Minecraft {mc!r}")
    return next((x["loader"]["version"] for x in loaders if experimental or x["loader"]["stable"]),
                loaders[0]["loader"]["version"])


def resolve_jar(kind: str, mc: str, experimental: bool = False) -> dict:
    """-> {mc, url, file, hashes, java, note, build}"""
    if mc == "latest":
        vs = list_versions(kind)
        if not vs:
            raise McsError(f"no {kind} versions found")
        mc = vs[0]
    # Velocity's version is its own (4.3.1), not Minecraft's, so Mojang can't say which Java it needs. PaperMC can.
    java = fill_java(mc) if kind == PROXY else mojang_java(mc)
    if kind == "vanilla":
        entry = next((v for v in mojang_manifest()["versions"] if v["id"] == mc), None)
        if not entry:
            raise McsError(f"Mojang has no version {mc!r}")
        srv = mojang_entry(entry["url"])["downloads"].get("server")
        if not srv:
            raise McsError(f"{mc} has no server download")
        return {"mc": mc, "url": srv["url"], "file": f"minecraft_server.{mc}.jar",
                "hashes": {"sha1": srv["sha1"]}, "java": java, "note": ""}
    if kind in FILL_TYPES:  # Paper, Folia and Velocity come from the same PaperMC service, in the same shape
        name = FILL_NAMES[kind]
        if mc not in fill_versions(kind):
            raise McsError(f"{name} has no version {mc!r}")
        b = fill_build(kind, mc, experimental)
        dl = b["downloads"]["server:default"]
        note = "" if b.get("channel") == "STABLE" else f"this {name} build is on the {b.get('channel')} channel"
        return {"mc": mc, "url": dl["url"], "file": dl["name"],
                "hashes": {"sha256": dl["checksums"]["sha256"]}, "java": java, "note": note, "build": str(b["id"])}
    if kind == "fabric":
        loader = fabric_loader(mc, experimental)
        installer = next((x["version"] for x in api_get("fabric", "/installer") if x["stable"]), None)
        if not installer:
            raise McsError("could not find a Fabric installer version")
        url = f"{PLATFORMS['fabric']['base']}/loader/{urllib.parse.quote(mc)}/{loader}/{installer}/server/jar"
        return {"mc": mc, "url": url, "file": f"fabric-server-mc.{mc}-loader.{loader}-launcher.{installer}.jar",
                "hashes": {}, "java": java, "loader_version": loader, "build": loader,
                "note": "Fabric publishes no checksum for this jar; its sha256 is recorded in mcs.json"}
    raise McsError(f"unknown server type {kind!r}")


# --------------------------------------------------------------------------
# server.properties: MCS writes only its own choices, then the server jar fills in the rest
# --------------------------------------------------------------------------
# "--initSettings" makes the jar write its settings and stop without making a world. 1.16.5 is the
# oldest version this was tested on; 1.12.2 ignores the option and starts the whole server.
INIT_SINCE = (1, 16, 5)


def jar_mc_version(jar: Path) -> str | None:
    """The Minecraft version a server jar is for, read from inside the jar."""
    try:
        with zipfile.ZipFile(jar) as z:
            names = set(z.namelist())
            if "install.properties" in names:  # Fabric's launcher
                m = re.search(r"^game-version=(\S+)", z.read("install.properties").decode("utf-8", "replace"), re.M)
                return m.group(1) if m else None
            if "version.json" in names:  # Mojang's jar, and Paper's
                return str(json.loads(z.read("version.json")).get("id") or "") or None
    except (OSError, ValueError, KeyError, AttributeError, zipfile.BadZipFile):
        pass
    return None


def settings_blocker(d: Path, jar: str) -> str | None:
    """Why the jar must not be asked to write its settings, or None if it is safe to."""
    if is_proxy(load_meta(d)):
        return "this is a Velocity proxy: its settings are in velocity.toml, not server.properties"
    if (d / level_name(d)).exists():
        return "the world already exists"
    if (d / "logs").is_dir() or (d / "usercache.json").exists():
        return "the server has run before"
    if not jar or jar == "NULL" or not (d / jar).is_file():
        return "no server jar is set"
    mc = jar_mc_version(d / jar)
    if not mc or not is_release(mc):
        return "cannot tell which Minecraft release this jar is"
    if tuple(int(x) for x in mc.split(".")) < INIT_SINCE:
        return f"Minecraft {mc} is too old to write its settings without starting"
    return None


def configured_jar(d: Path) -> str:
    conf = d / "service.conf"
    lines = conf.read_text(encoding="utf-8", errors="replace").splitlines() if conf.is_file() else []
    return next((x[7:].strip().strip("\"'") for x in lines if x.startswith("SERVER=")), "")


def write_settings(name: str) -> bool:
    """Have the server complete server.properties, inside the same sandbox a running server has.
    Failing is harmless: the first start fills the file in anyway."""
    d = inst_dir(name)
    why = settings_blocker(d, configured_jar(d))
    if why:
        say(f"server.properties left as it is: {why}.")
        return False
    say("Asking the server to complete server.properties (no world is made yet)...")
    try:
        ok = subprocess.run(["systemctl", "start", f"MCSinit@{name}.service"], timeout=660).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    if not ok:
        warn(f"that did not work (see: journalctl -u MCSinit@{name}). "
             "The first start will fill in server.properties instead.")
    return ok


def cmd_settings(a) -> int:
    if a.check is not None:  # used by MCS-init, inside the sandbox
        why = settings_blocker(inst_dir(a.instance), a.check)
        if why:
            say(f"MCS: not writing settings: {why}.")
        return 3 if why else 0
    write_settings(a.instance)
    return 0


# --------------------------------------------------------------------------
# Is there a newer server jar? (#27) Calm: it informs, it never updates by itself.
# --------------------------------------------------------------------------
def current_build(meta: dict) -> str:
    """The Paper build or Fabric loader a server's jar is. Recorded since #27; older downloads: read from the name."""
    if meta.get("build"):
        return str(meta["build"])
    jar = meta.get("jar", "")
    m = (re.fullmatch(r"paper-.+-(\d+)\.jar", jar) if meta.get("type") == "paper"
         else re.fullmatch(r"fabric-server-mc\..+-loader\.(.+)-launcher\..+\.jar", jar) if meta.get("type") == "fabric"
         else None)
    return m.group(1) if m else ""


def jar_news(meta: dict) -> dict:
    """What is newer than what a server runs. A server on a release hears only about releases; one already on a
    snapshot or pre-release hears about those too. -> {type, mc, newer_mc, build, newer_build}"""
    kind, mc = meta.get("type", ""), meta.get("mc", "")
    out = {"type": kind, "mc": mc, "newer_mc": "", "build": current_build(meta), "newer_build": ""}
    if kind not in JAR_TYPES or not MC_VERSION_RE.fullmatch(mc):  # mcs.json can be edited: check before asking a site
        return out
    testing = not is_release(mc)
    every = list_versions(kind, experimental=True)  # the order of all of them says which is newer
    allowed = list_versions(kind, experimental=testing)
    newer = [v for v in allowed if mc in every and v in every and every.index(v) < every.index(mc)]
    if kind in FILL_TYPES and not testing:
        # PaperMC lists a new version as soon as its first test build is out: it counts once it has a stable build.
        newer = [v for v in newer[:3] if any(b.get("channel") == "STABLE"
                                             for b in api_get(kind, f"/versions/{urllib.parse.quote(v)}/builds"))]
    out["newer_mc"] = newer[0] if newer else ""
    if kind in FILL_TYPES and out["build"].isdigit() and mc in every:
        best = fill_build(kind, mc, experimental=testing)
        # a test build is news only to a server that is already testing
        if best["id"] > int(out["build"]) and (testing or best.get("channel") == "STABLE"):
            out["newer_build"] = str(best["id"])
    if kind == "fabric" and out["build"] and mc in every:
        loaders = [x["loader"]["version"] for x in api_get("fabric", f"/loader/{urllib.parse.quote(mc)}")]
        best = fabric_loader(mc, experimental=testing)
        if best in loaders and out["build"] in loaders and loaders.index(best) < loaders.index(out["build"]):
            out["newer_build"] = best
    return out


def cmd_newer(a) -> int:
    d = inst_dir(a.instance)
    n = jar_news(load_meta(d))
    if not n["mc"]:
        say(f"{a.instance}: no record of what it runs, so nothing to compare.")
        return 0
    say(f"{a.instance}: {n['type']} {n['mc']}" + (f" (build {n['build']})" if n["build"] else ""))
    if n["newer_mc"]:
        say(f"  newer Minecraft: {n['newer_mc']}. Back up first: a world opened in a newer version cannot go back.")
    if n["newer_build"]:
        say(f"  newer {n['type']} build for {n['mc']}: {n['newer_build']} (download {n['mc']} again to get it)")
    if not n["newer_mc"] and not n["newer_build"]:
        say("  nothing newer.")
    return 0


def cmd_versions(a) -> int:
    vs = list_versions(a.type, a.experimental)
    if a.json:
        say(json.dumps(vs))
    else:
        for v in vs[: a.limit]:
            say(v)
    return 0


def cmd_jar(a) -> int:
    d = inst_dir(a.instance)
    same_kind(a.instance, load_meta(d), a.type)
    proxy = a.type == PROXY
    r = resolve_jar(a.type, a.mc, a.experimental)
    say(f"{a.type} {r['mc']}: {r['file']}" + (f"  (needs Java {r['java']})" if r["java"] else ""))
    if r["note"]:
        warn(r["note"])
    if a.dry_run:
        say(f"would download {r['url']}")
        return 0
    sha = download(r["url"], d, r["file"], r["hashes"])
    say(f"saved {d / r['file']}  sha256 {sha}")
    conf = ensure_conf(d)
    set_conf(conf, "SERVER", r["file"])
    if r["java"]:
        home = find_java(int(r["java"]))
        if home:
            set_conf(conf, "JAVA_HOME", home)
            say(f"service.conf: SERVER={r['file']}  JAVA_HOME={home}")
        else:
            warn(f"{'Velocity' if proxy else 'Minecraft'} {r['mc']} needs Java {r['java']} but it is not installed under /usr/lib/jvm. "
                 f"Install it (Debian: sudo apt install openjdk-{r['java']}-jre-headless) "
                 f"and set JAVA_HOME in service.conf.")
    meta = load_meta(d)
    prev = meta.get("mc")
    # On a proxy "mc" is Velocity's own version (such as 4.3.1): one Velocity serves many Minecraft versions.
    meta.update({"type": a.type, "mc": r["mc"], "jar": r["file"], "jar_sha256": sha})
    if r.get("build"):
        meta["build"] = r["build"]  # the Paper build or Fabric loader, so the newer-jar check can compare (#27)
    else:
        meta.pop("build", None)
    meta.pop("jar_changed", None)  # a fresh download
    if checked_with(r["hashes"]):
        meta["jar_checked"] = checked_with(r["hashes"])
    else:
        meta.pop("jar_checked", None)  # Fabric: nothing published to check against
    if a.type == "vanilla":
        meta.pop("loader", None)  # vanilla takes no mods
    else:
        meta["loader"] = a.type  # "paper", "folia", "fabric" or "velocity"
    if prev and prev != r["mc"] and meta.get("mods"):
        warn(f"Minecraft version changed {prev} -> {r['mc']}; run 'MCSfetch update {a.instance}' to move your mods.")
    if proxy:
        if not (d / VELOCITY_TOML).exists():
            port = meta.get("port") if isinstance(meta.get("port"), int) else PROXY_PORT
            if write_velocity_toml(d, d / r["file"], port):
                say(f"velocity.toml written: players connect to port {port}. Change it there (bind = ...).")
                meta.pop("port", None)  # from now on velocity.toml says which port
            else:
                warn(f"could not find Velocity's default settings in the jar. Velocity writes velocity.toml itself "
                     f"on the first start, on port 25565: change bind in it to {port} (or another free port).")
        save_meta(d, meta)
        return 0  # no server.properties to complete: a proxy has none
    save_meta(d, meta)
    if INSTANCES == mcspaths.MCS_HOME / "instance" and not settings_blocker(d, r["file"]):
        write_settings(a.instance)
    return 0


# --------------------------------------------------------------------------
# Mods / plugins
# --------------------------------------------------------------------------
def target_dir(d: Path, meta: dict) -> Path:
    return d / ("plugins" if meta.get("type") in PLUGIN_TYPES else "mods")


def cmd_record(a) -> int:
    """Write down what a server already runs (one carried over from elsewhere). Downloads nothing."""
    d = inst_dir(a.instance)
    meta = load_meta(d)
    if meta.get("type") and meta.get("mc"):
        raise McsError(f"{a.instance} is already recorded as {meta['type']} {meta['mc']}; use 'MCSfetch jar' to change what it runs")
    if not MC_VERSION_RE.fullmatch(a.mc):
        raise McsError("give the Minecraft version the server actually runs, such as 1.21.11")
    same_kind(a.instance, meta, a.type)
    meta.update({"type": a.type, "mc": a.mc})
    if a.type == "vanilla":
        meta.pop("loader", None)
    else:
        meta["loader"] = a.type
    save_meta(d, meta)
    say(f"recorded {a.instance} as {a.type} {a.mc}. Nothing was downloaded, and the server jar was not changed.")
    return 0


def need_ctx(d: Path, a) -> dict:
    meta = load_meta(d)
    if getattr(a, "mc", None):
        meta["mc"] = a.mc
    if getattr(a, "loader", None):
        meta["loader"] = a.loader
        if "type" not in meta:
            meta["type"] = "paper" if a.loader == "paper" else a.loader
    if not meta.get("mc") or not meta.get("loader"):
        raise McsError("don't know this instance's Minecraft version / loader. "
                       "Run 'MCSfetch jar' first, or pass --mc VERSION --loader fabric|quilt|forge|neoforge|paper")
    if meta["loader"] not in MR_LOADERS:
        raise McsError(f"unsupported loader {meta['loader']!r}")
    return meta


# --------------------------------------------------------------------------
# Direct sources: Geyser, Floodgate, ViaVersion and ViaBackwards from their makers' own downloads.
# Modrinth and Hangar are not always up to date for these, and they matter most on the day a new Minecraft is out.
# --------------------------------------------------------------------------
# "geyser": which of GeyserMC's downloads fits each server type. "via": the ViaVersion team's repository name.
# "modrinth": where a server type is not covered here, the Modrinth project that is (Fabric builds).
DIRECT = {
    "geyser": {"title": "Geyser", "geyser": {"velocity": "velocity", "paper": "spigot", "folia": "spigot",
                                             "fabric": "fabric"}},
    "floodgate": {"title": "Floodgate", "geyser": {"velocity": "velocity", "paper": "spigot", "folia": "spigot"},
                  "modrinth": {"fabric": "floodgate"}},
    # On Fabric, ViaFabric carries ViaVersion inside it: a second ViaVersion jar beside it hangs the server (#96).
    "viaversion": {"title": "ViaVersion", "via": "ViaVersion", "modrinth": {"fabric": "viafabric"}},
    "viabackwards": {"title": "ViaBackwards", "via": "ViaBackwards", "modrinth": {"fabric": "viabackwards"}},
}
HANGAR_PLATFORM = {"velocity": "VELOCITY", "paper": "PAPER", "folia": "PAPER"}
SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _sha256(value, what: str) -> str:
    """A published sha256, or a refusal: these downloads are never taken without one."""
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value.lower()):
        raise McsError(f"{what}: the download service gave no usable sha256, so it is not downloaded")
    return value.lower()


def geyser_file(project: str, platform: str) -> dict:
    """The newest build of Geyser or Floodgate for one platform, from GeyserMC's download service."""
    b = api_get("geysermc", f"/{project}/versions/latest/builds/latest")
    dl = (b.get("downloads") or {}).get(platform)
    if not dl:
        raise McsError(f"GeyserMC has no {platform} download of {project}")
    version, build = str(b["version"]), int(b["build"])
    # The address is made here from the parts, not taken from the answer: it can only point at GeyserMC's service.
    url = (f"{PLATFORMS['geysermc']['base']}/{project}/versions/{urllib.parse.quote(version)}"
           f"/builds/{build}/downloads/{platform}")
    return {"version_id": f"{version}+b{build}", "version": f"{version} (build {build})", "file": dl["name"],
            "url": url, "hashes": {"sha256": _sha256(dl.get("sha256"), dl["name"])}, "site": "GeyserMC"}


def via_release(repo: str) -> dict:
    """The newest full release of ViaVersion or ViaBackwards, from the team's GitHub releases."""
    r = api_get("via-github", f"/{repo}/releases/latest")
    if r.get("draft") or r.get("prerelease"):  # "latest" leaves these out already; this is belt and braces
        raise McsError(f"{repo}: GitHub's newest release is marked as a test build")
    jars = [x for x in r.get("assets", []) if x.get("name", "").startswith(f"{repo}-") and x["name"].endswith(".jar")]
    if len(jars) != 1:
        raise McsError(f"{repo} {r.get('tag_name')}: expected one {repo} jar in the release, found {len(jars)}")
    a = jars[0]
    url = a.get("browser_download_url", "")
    # the link must be the team's own release, not anywhere else on GitHub
    if not url.startswith(f"https://github.com/ViaVersion/{repo}/releases/download/"):
        raise McsError(f"{repo}: the release's download link is not in the {repo} repository, refusing it")
    algo, _, digest = (a.get("digest") or "").partition(":")
    if algo != "sha256":
        raise McsError(f"{a['name']}: GitHub gave no sha256 for this file, so it is not downloaded")
    tag = str(r["tag_name"])
    return {"version_id": tag, "version": tag, "file": a["name"], "url": url,
            "hashes": {"sha256": _sha256(digest, a["name"])}, "site": "GitHub"}


def via_snapshot(repo: str, loader: str) -> dict:
    """The newest test build ("Snapshot" channel) of ViaVersion or ViaBackwards, from Hangar. On the day a new
    Minecraft comes out, this is often the only build that knows it."""
    plat = HANGAR_PLATFORM[loader]
    found = api_get("via-hangar", f"/{repo}/versions", {"limit": 5, "offset": 0, "channel": "Snapshot"})
    for v in found.get("result", []):
        dl = (v.get("downloads") or {}).get(plat)
        if not dl:
            continue
        url, info = dl.get("downloadUrl") or "", dl.get("fileInfo") or {}
        if not url.startswith(f"https://hangarcdn.papermc.io/plugins/ViaVersion/{repo}/"):
            raise McsError(f"{repo}: Hangar's download is not in the ViaVersion team's {repo} project, refusing it")
        return {"version_id": str(v["name"]), "version": f"{v['name']} (test build)", "file": info["name"],
                "url": url, "hashes": {"sha256": _sha256(info.get("sha256Hash"), info["name"])}, "site": "Hangar"}
    raise McsError(f"{repo}: Hangar lists no {plat.title()} test build")


def _ver(v: str) -> tuple:
    """"5.12.4-SNAPSHOT+1147" -> (5, 12, 4): the release a test build leads up to. Just the leading numbers."""
    m = re.match(r"\d+(?:\.\d+)*", v)
    return tuple(int(x) for x in m.group().split(".")) if m else ()


def direct_file(ref: str, loader: str, test_builds: bool) -> dict:
    """What to download for one of the DIRECT add-ons on this server type."""
    spec = DIRECT[ref]
    if "geyser" in spec:
        if loader not in spec["geyser"]:
            raise McsError(f"{spec['title']} has no {loader} build")
        if loader == "folia":
            warn(f"{spec['title']} on Folia: GeyserMC's Paper build is used. Whether it runs on Folia is not "
                 f"checked by Magrathea; watch the console the first time.")
        return geyser_file(ref, spec["geyser"][loader])
    if loader not in HANGAR_PLATFORM:
        raise McsError(f"{spec['title']} has no {loader} build")
    release = via_release(spec["via"])
    if not test_builds:
        return release
    snap = via_snapshot(spec["via"], loader)
    if _ver(release["version_id"]) >= _ver(snap["version_id"]):  # a release has caught up: take it
        return release
    warn(f"{spec['title']}: test build {snap['version_id']}. Use it on a test server, or until a full release "
         f"knows your Minecraft version.")
    return snap


BETA_HINT = 'only beta/alpha builds exist; tick "Allow test builds" on the web page, or use --allow-beta'


DISABLED = ".disabled"  # how operators switch a mod off by hand: x.jar renamed to x.jar.disabled


def jar_here(dest: Path, name: str) -> bool:
    """Is a tracked jar in the folder, switched on (x.jar) or off by hand (x.jar.disabled)? Either way it is there:
    not missing, and not a reason to download it again."""
    return bool(name) and ((dest / name).is_file() or (dest / (name + DISABLED)).is_file())


class Resolver:
    """Works out which files to install: the mod plus its required dependencies."""

    def __init__(self, meta: dict, allow_beta: bool, deps: bool = True, dest: Path | None = None):
        self.meta, self.allow_beta, self.deps = meta, allow_beta, deps
        self.mc, self.loader = meta["mc"], meta["loader"]
        # A record whose jar is no longer in the folder doesn't count as installed: adding it again downloads it.
        self.installed = {k: m for k, m in meta.get("mods", {}).items()
                          if dest is None or jar_here(dest, m.get("file", ""))}
        self.plan: dict[str, dict] = {}
        self.manual: list[str] = []
        self._projects: dict[str, dict] = {}

    # -- Modrinth --
    def mr_project(self, ref: str) -> dict:
        if ref not in self._projects:
            self._projects[ref] = api_get("modrinth", f"/project/{urllib.parse.quote(ref)}")
        return self._projects[ref]

    def mr_version(self, project: str, title: str) -> dict:
        # A Velocity plugin is not tied to one Minecraft version, and the proxy's "mc" is Velocity's own version.
        ask = {"loaders": json.dumps(MR_LOADERS[self.loader])}
        if self.loader != PROXY:
            ask["game_versions"] = json.dumps([self.mc])
        vs = api_get("modrinth", f"/project/{urllib.parse.quote(project)}/version", ask)
        vs.sort(key=lambda v: v["date_published"], reverse=True)
        pick = [v for v in vs if v["version_type"] == "release"]
        if not pick and self.allow_beta:
            pick = vs
        if not pick:
            hint = f" ({BETA_HINT})" if vs else ""
            raise McsError(f"{title}: no {self.loader} build" + ("" if self.loader == PROXY else f" for Minecraft {self.mc}") + hint)
        return pick[0]

    def add_modrinth(self, ref: str, by: str | None, version_id: str | None = None, force: bool = False) -> None:
        proj = self.mr_project(ref)
        key = f"modrinth:{proj['id']}"
        if key in self.plan or (key in self.installed and not force):
            if key in self.plan and by:
                self.plan[key]["required_by"].append(by)
            return
        if proj.get("server_side") == "unsupported":
            raise McsError(f"{proj['title']} is client-only and does nothing on a server")
        v = api_get("modrinth", f"/version/{version_id}") if version_id else self.mr_version(proj["id"], proj["title"])
        f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
        hashes = {k: f["hashes"][k] for k in ("sha512", "sha1") if k in f["hashes"]}
        self.plan[key] = {"source": "modrinth", "project": proj["id"], "slug": proj["slug"],
                          "title": proj["title"], "version_id": v["id"], "version": v["version_number"],
                          "file": f["filename"], "url": f["url"], "hashes": hashes,
                          "explicit": by is None, "required_by": [by] if by else []}
        if self.deps:
            for dep in v.get("dependencies", []):
                pid, vid = dep.get("project_id"), dep.get("version_id")
                if not pid and vid:
                    pid = api_get("modrinth", f"/version/{urllib.parse.quote(vid)}")["project_id"]
                if not pid:
                    continue
                if dep["dependency_type"] == "required":
                    self.add_modrinth(pid, key, vid)
                elif dep["dependency_type"] == "incompatible" and f"modrinth:{pid}" in self.installed:
                    warn(f"{proj['title']} is incompatible with installed {self.installed[f'modrinth:{pid}']['title']}")

    # -- CurseForge --
    def cf_mod(self, ref: str) -> dict:
        if ref not in self._projects:
            if ref.isdigit():
                self._projects[ref] = api_get("curseforge", f"/mods/{ref}")["data"]
            else:
                hits = api_get("curseforge", "/mods/search", {"gameId": CF_GAME_MINECRAFT, "classId": CF_CLASS_MODS, "slug": ref})["data"]
                if not hits:
                    raise McsError(f"CurseForge has no mod with slug {ref!r}")
                self._projects[ref] = hits[0]
        return self._projects[ref]

    def add_curseforge(self, ref: str, by: str | None, force: bool = False) -> None:
        if self.loader in PLUGIN_TYPES:
            raise McsError("CurseForge mods are not Paper plugins; use --source modrinth for plugins")
        mod = self.cf_mod(ref)
        key = f"curseforge:{mod['id']}"
        if key in self.plan or (key in self.installed and not force):
            if key in self.plan and by:
                self.plan[key]["required_by"].append(by)
            return
        files = api_get("curseforge", f"/mods/{mod['id']}/files", {
            "gameVersion": self.mc, "modLoaderType": CF_LOADERS[self.loader], "pageSize": 50})["data"]
        files.sort(key=lambda x: x["fileDate"], reverse=True)
        pick = [x for x in files if x["releaseType"] == 1] or (files if self.allow_beta else [])
        if not pick:
            hint = f" ({BETA_HINT})" if files else ""
            raise McsError(f"{mod['name']}: no {self.loader} build for Minecraft {self.mc} on CurseForge{hint}")
        f = pick[0]
        if not f.get("downloadUrl"):
            site = (mod.get("links") or {}).get("websiteUrl", "")
            self.manual.append(f"{mod['name']}: the author does not allow downloads through third-party tools. "
                               f"Download {f['fileName']} yourself from {site} and put it in the mods folder.")
            return
        hashes = {"sha1": h["value"] for h in f.get("hashes", []) if h.get("algo") == 1}
        self.plan[key] = {"source": "curseforge", "project": str(mod["id"]), "slug": mod.get("slug", ""),
                          "title": mod["name"], "version_id": str(f["id"]), "version": f["displayName"],
                          "file": f["fileName"], "url": f["downloadUrl"], "hashes": hashes,
                          "explicit": by is None, "required_by": [by] if by else []}
        if self.deps:
            for dep in f.get("dependencies", []):
                if dep.get("relationType") == 3:
                    self.add_curseforge(str(dep["modId"]), key)

    # -- the makers' own downloads (DIRECT) --
    def add_direct(self, ref: str, by: str | None, force: bool = False) -> None:
        spec = DIRECT.get(ref.lower())
        if not spec:
            raise McsError(f"no direct download for {ref!r} (there is one for: {', '.join(DIRECT)})")
        ref = ref.lower()
        if self.loader in spec.get("modrinth", {}):  # not published there for this server type: Modrinth has it
            alt = spec["modrinth"][self.loader]
            say(f"{spec['title']}: for {self.loader} this comes from Modrinth ({alt})")
            self.add_modrinth(alt, by, force=force)
            return
        key = f"direct:{ref}"
        if key in self.plan or (key in self.installed and not force):
            return
        pick = direct_file(ref, self.loader, self.allow_beta)
        had = self.installed.get(key, {})
        if had.get("site") == "Hangar" and pick["site"] == "GitHub" and _ver(pick["version_id"]) < _ver(had["version_id"]):
            # Test builds are off now, but the full release is older than the test build in use: going back could
            # drop support for the Minecraft version the server runs. Stay until a release catches up.
            say(f"{spec['title']}: staying on test build {had['version_id']} until a full release is newer "
                f"(newest release: {pick['version_id']})")
            return
        self.plan[key] = {"source": "direct", "project": ref, "slug": ref, "title": spec["title"], **pick,
                          "explicit": by is None, "required_by": [by] if by else []}

    def add(self, spec: str, default_source: str, force: bool = False) -> None:
        src, _, ref = spec.partition(":")
        if not ref:
            src, ref = default_source, spec
        if src == "modrinth":
            self.add_modrinth(ref, None, force=force)
        elif src == "curseforge":
            self.add_curseforge(ref, None, force=force)
        elif src == "direct":
            self.add_direct(ref, None, force=force)
        else:
            raise McsError(f"unknown source {src!r} (use modrinth, curseforge or direct)")


def apply_plan(d: Path, meta: dict, rs: Resolver, dry: bool, only_changed: bool = False) -> int:
    dest = target_dir(d, meta)
    mods = meta.setdefault("mods", {})
    todo = {k: e for k, e in rs.plan.items()
            if not (only_changed and k in mods and mods[k]["version_id"] == e["version_id"])}
    for k, e in todo.items():
        old = mods.get(k)
        tag = "update" if old else "install"
        why = f"  (needed by {', '.join(rs.plan[r]['title'] for r in e['required_by'] if r in rs.plan)})" if e["required_by"] else ""
        say(f"{tag}: {e['title']} {e['version']}  -> {e['file']}{why}")
    for m in rs.manual:
        warn(m)
    if dry or not todo:
        return 2 if rs.manual else 0
    for k, e in todo.items():
        sha = download(e["url"], dest, e["file"], e["hashes"])
        old = mods.get(k)
        if old and old["file"] != e["file"]:
            try:
                (dest / safe_name(old["file"])).unlink()
            except (FileNotFoundError, McsError):
                pass
        mods[k] = {x: e[x] for x in ("source", "project", "slug", "title", "version_id", "version", "file")}
        if e.get("site"):  # a direct download: which maker's site it came from
            mods[k]["site"] = e["site"]
        mods[k]["sha256"] = sha
        if checked_with(e["hashes"]):  # some CurseForge files come with no hash: those get no "checked"
            mods[k]["checked"] = checked_with(e["hashes"])
        mods[k]["explicit"] = e["explicit"] or bool(old and old.get("explicit"))
        mods[k]["required_by"] = sorted(set(e["required_by"]) | set((old or {}).get("required_by", [])))
        for other in [o for o, m in mods.items() if o != k and m.get("file") == e["file"]]:
            # The download replaced the jar another record pointed at: one jar, one record.
            gone = mods.pop(other)
            mods[k]["explicit"] = mods[k]["explicit"] or bool(gone.get("explicit"))
            mods[k]["required_by"] = sorted(set(mods[k]["required_by"]) | set(gone.get("required_by", [])))
            for m in mods.values():
                m["required_by"] = sorted({k if r == other else r for r in m.get("required_by", [])})
            say(f"  {gone.get('title', other)} was recorded for the same file; that record is dropped")
        save_meta(d, meta)  # after each file, so an interrupted run stays consistent
    say(f"done: {len(todo)} file(s) in {dest}")
    return 2 if rs.manual else 0


def cmd_add(a) -> int:
    d = inst_dir(a.instance)
    meta = need_ctx(d, a)
    rs = Resolver(meta, a.allow_beta, not a.no_deps, dest=target_dir(d, meta))
    errors = 0
    for spec in a.mods:
        try:
            rs.add(spec, a.source)
        except McsError as e:
            warn(str(e))
            errors += 1
    rc = apply_plan(d, meta, rs, a.dry_run)
    return 1 if errors else rc


def cmd_needs(a) -> int:
    """Install what one mod needs, by asking the site it came from (issue #22). The mod check reads the jar and
    knows a dependency is missing, but only by its mod id; the site's record names the actual project."""
    d = inst_dir(a.instance)
    adopt(d, load_meta(d))  # a jar put in by hand gets looked up first, the same way "update" does it
    meta = need_ctx(d, a)
    mods = meta.get("mods", {})
    key = next((k for k, m in mods.items() if m["file"] == a.mod), None) or find_mod(mods, a.mod)
    if not key:
        note = meta.get("untracked", {}).get(a.mod, {}).get("note", "")
        raise McsError(f"{a.mod}: no site Magrathea checks knows this file, so what it needs can't be looked up"
                       f"{' (' + note + ')' if note else ''}. Search for the missing mod under Add mods instead.")
    dest = target_dir(d, meta)
    missing = {k for k, m in mods.items() if not jar_here(dest, m["file"])}
    source = mods[key]["source"]
    if source not in NEEDS:
        raise McsError(f"{mods[key]['title']} came from {source}, where Magrathea can't look up what it needs yet. "
                       f"Search for the missing mod under Add mods instead.")
    rs = Resolver(meta, a.allow_beta)
    NEEDS[source](rs, key, missing)
    if not rs.plan and not rs.manual:
        say(f"{mods[key]['title']}: its page on {mods[key]['source'].title()} lists nothing else it needs that is "
            f"not installed. The jar may ask for a mod the page leaves out: search for it under Add mods.")
        return 0
    return apply_plan(d, meta, rs, a.dry_run)


def cmd_update(a) -> int:
    d = inst_dir(a.instance)
    # Jars put in by hand join the check when their source can be found. This uses the record as saved, so a
    # --mc or --loader given for this one run is never written into mcs.json.
    adopt(d, load_meta(d))
    recheck(d, load_meta(d))
    meta = need_ctx(d, a)
    mods = meta.get("mods", {})
    if not mods:
        say("nothing tracked yet; install mods with 'MCSfetch add'.")
        return 0
    rs = Resolver(meta, a.allow_beta)
    for key, m in mods.items():
        if m.get("keep"):
            say(f"kept as it is: {m['title']} (you chose to keep your own version; turn that off to update it)")
            continue
        try:
            rs.add(f"{m['source']}:{m['project']}", m["source"], force=True)
        except McsError as e:
            warn(str(e))
    for k, e in rs.plan.items():  # keep dependencies marked as dependencies
        if k in mods:
            e["explicit"] = bool(mods[k].get("explicit"))
    changed = [k for k, e in rs.plan.items() if k not in mods or mods[k]["version_id"] != e["version_id"]]
    if not changed:
        say("everything is up to date.")
        return 0
    rc = apply_plan(d, meta, rs, dry=not a.apply, only_changed=True)
    if not a.apply:
        say("\n(dry run: add --apply to install)")
    return rc


def cmd_list(a) -> int:
    d = inst_dir(a.instance)
    meta = load_meta(d)
    mods = meta.get("mods", {})
    if a.json:
        say(json.dumps({k: v for k, v in meta.items()}, indent=2))
        return 0
    say(f"{a.instance}: {meta.get('type', '?')} {meta.get('mc', '?')}  loader={meta.get('loader', '-')}")
    for k, m in sorted(mods.items(), key=lambda kv: kv[1]["title"].lower()):
        tag = "(dependency) " if not m.get("explicit") else "(put in by hand) " if m.get("uploaded") else ""
        tag += "(changed since checked) " if m.get("changed") else f"({m['checked']} ok) " if m.get("checked") else ""
        tag += "(kept, not updated) " if m.get("keep") else ""
        say(f"  {m['title']:<32} {m['version']:<24} {tag}[{k}]")
    if not mods:
        say("  no mods tracked by MCSfetch")
    for name, u in sorted(meta.get("untracked", {}).items()):
        say(f"  not tracked: {name}: {u.get('note', '')}")
    return 0


def cmd_remove(a) -> int:
    d = inst_dir(a.instance)
    meta = load_meta(d)
    mods = meta.get("mods", {})
    dest = target_dir(d, meta)
    key = find_mod(mods, a.mod)
    if not key:
        raise McsError(f"{a.mod!r} is not tracked; see 'MCSfetch list {a.instance}'")
    # required_by lists the mods that need this one.
    dependents = [mods[r]["title"] for r in mods[key].get("required_by", []) if r in mods]
    if dependents and not a.force:
        raise McsError(f"{mods[key]['title']} is required by: {', '.join(dependents)} (use --force)")
    removed = [key]
    if a.prune:
        while True:
            orphans = [k for k, m in mods.items() if k not in removed and not m.get("explicit")
                       and all(r in removed for r in m.get("required_by", []))]
            if not orphans:
                break
            removed += orphans
    for k in removed:
        m = mods.pop(k)
        say(f"remove: {m['title']} ({m['file']})")
        if any(o.get("file") == m["file"] for o in mods.values()):  # one jar, one record: never delete a shared file
            say(f"  {m['file']} is kept: another record still uses it")
            continue
        if not a.dry_run:
            for name in (safe_name(m["file"]), safe_name(m["file"]) + DISABLED):  # whichever of the two is there
                try:
                    (dest / name).unlink()
                except FileNotFoundError:
                    pass
    for m in mods.values():
        m["required_by"] = [r for r in m.get("required_by", []) if r not in removed]
    if not a.dry_run:
        save_meta(d, meta)
    return 0


# --------------------------------------------------------------------------
# Jars put in by hand (uploaded on the web page, or copied in): find out where each one came from,
# so that "update" covers it like a mod Magrathea installed itself.
# --------------------------------------------------------------------------
def file_hashes(path: Path) -> dict[str, str]:
    """The checksums of a file that the download sites use to look files up, read in one pass."""
    hs = {"sha1": hashlib.sha1(), "sha512": hashlib.sha512(), "sha256": hashlib.sha256()}
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            for h in hs.values():
                h.update(chunk)
    return {k: h.hexdigest() for k, h in hs.items()}


def _same_name(a: str, b: str) -> bool:
    """Do two mod names match, ignoring case, spaces and punctuation? ('Fabric API' and 'fabric-api')"""
    def squash(x: str) -> str:
        return re.sub(r"[^a-z0-9]", "", str(x).lower())
    return bool(squash(a)) and squash(a) == squash(b)


def identify_modrinth(jar: Path, hashes: dict, meta: dict) -> dict:
    """Ask Modrinth which published file this is. -> {"found": record} or {"note": why not} or {}."""
    try:
        v = api_get("modrinth", f"/version_file/{hashes['sha1']}", {"algorithm": "sha1"})
    except NotFound:
        v = None
    if isinstance(v, dict) and v.get("project_id") and v.get("id"):
        proj = api_get("modrinth", f"/project/{urllib.parse.quote(str(v['project_id']))}")
        loaders = v.get("loaders") or []
        if loaders and not set(loaders) & set(MR_LOADERS.get(meta.get("loader", ""), [])):
            return {"note": f"{proj['title']} {v['version_number']} is made for {', '.join(loaders)}, "
                            f"not for this server, so it is not tracked."}
        # Found by its sha1, so the jar is byte for byte a file Modrinth publishes: that is the hash check.
        return {"found": {"source": "modrinth", "project": proj["id"], "slug": proj["slug"], "title": proj["title"],
                          "version_id": v["id"], "version": v["version_number"], "checked": "sha1"}}
    # No published file has these contents. If the jar names a mod that Modrinth has, it was probably
    # rebuilt or changed, which the operator may well have done on purpose: say so plainly, without alarm.
    own = mcsmodcheck.read_jar(jar) or {}
    if own.get("id"):
        try:
            proj = api_get("modrinth", f"/project/{urllib.parse.quote(own['id'])}")
        except NotFound:
            proj = None
        if isinstance(proj, dict) and (_same_name(proj.get("title", ""), own.get("name", ""))
                                       or _same_name(proj.get("slug", ""), own["id"])):
            return {"note": f"Does not match any file published for {proj['title']} on Modrinth. If you built or "
                            f"changed it yourself, that is expected; it just can't be checked for updates."}
    return {}


# Where to look a jar up, in order; the first that recognises it wins. Modrinth stays last, as the fallback:
# it is the most open of the sites. CurseForge (its lookup needs the key broker) and Hangar (Paper plugins)
# go in front of it when they are added (issue #80). Each takes (jar, its checksums, mcs.json) and answers like
# identify_modrinth.
IDENTIFY = [("Modrinth", identify_modrinth)]


# --------------------------------------------------------------------------
# What a mod needs (issue #22). The jar names each mod it needs only by its mod id; the site the jar came from
# lists them as projects it can download. One lookup per site, like IDENTIFY above.
# --------------------------------------------------------------------------
def needs_modrinth(rs: Resolver, key: str, missing: set[str]) -> None:
    """Plan the required dependencies Modrinth lists for the tracked mod `key`'s version. Ones already tracked are
    skipped, except those in `missing` (tracked, but their file is gone). Optional ones are left alone."""
    v = api_get("modrinth", f"/version/{urllib.parse.quote(rs.installed[key]['version_id'])}")
    for dep in v.get("dependencies", []):
        pid, vid = dep.get("project_id"), dep.get("version_id")
        if not pid and vid:
            pid = api_get("modrinth", f"/version/{urllib.parse.quote(vid)}")["project_id"]
        if pid and dep["dependency_type"] == "required":
            rs.add_modrinth(pid, key, vid, force=f"modrinth:{pid}" in missing)


# Which sites can say what a mod needs, by the "source" recorded for it in mcs.json. Each takes (the Resolver, the
# mod's key, the keys whose files are gone) and adds to the Resolver's plan. CurseForge goes here with #80: its
# file record lists dependencies (relationType 3 is "required"), but the key broker must first allow
# /mods/{id}/files/{file}. Hangar (Paper plugins) after that.
NEEDS = {"modrinth": needs_modrinth}


def adopt(d: Path, meta: dict) -> int:
    """Record the jars in mods/ (plugins/ on Paper) that mcs.json does not know yet. Returns how many were adopted.

    A jar a site recognises is recorded like an installed mod ("uploaded": true marks where it came from).
    The rest are listed under "untracked" with the reason, so the web page can show them. Only mcs.json is
    written; no jar is moved, renamed or deleted.
    """
    if not meta.get("loader"):
        return 0
    dest = target_dir(d, meta)
    mods = meta.setdefault("mods", {})
    known = {m["file"] for m in mods.values()}
    jars = sorted(p for p in dest.glob("*.jar") if p.is_file() and not p.name.startswith(".")) if dest.is_dir() else []
    untracked: dict[str, dict] = {}
    adopted = 0
    for jar in jars:
        if jar.name in known:
            continue
        hashes = file_hashes(jar)
        try:
            safe_name(jar.name)  # remove and update only ever touch names that pass this
        except McsError:
            untracked[jar.name] = {"sha256": hashes["sha256"],
                                   "note": "Its file name has characters Magrathea does not handle. Rename it to track it."}
            continue
        answer, note = {}, ""
        for site, ask in IDENTIFY:
            try:
                answer = ask(jar, hashes, meta)
            except (McsError, KeyError, TypeError) as e:  # one site down or odd must not stop the rest, or the update check
                warn(f"{jar.name}: could not ask {site} ({e})")
                answer = {}
            note = note or answer.get("note", "")
            if answer.get("found"):
                break
        rec = answer.get("found")
        key = f"{rec['source']}:{rec['project']}" if rec else ""
        if rec and key in mods and not jar_here(dest, mods[key].get("file", "")):
            # The record's own jar is gone (deleted, or replaced by hand under another name): this jar is the copy
            # now. Point the record at it rather than call it a second copy of a file that isn't there.
            old = mods[key]
            say(f"tracking: {rec['title']} {rec['version']} is now {jar.name} (its recorded file {old.get('file')} "
                f"is gone)")
            mods[key] = {**rec, "file": jar.name, "sha256": hashes["sha256"], "explicit": old.get("explicit", True),
                         "required_by": old.get("required_by", []), "uploaded": True}
            known.add(jar.name)
            adopted += 1
            continue
        if rec and key in mods:
            note = f"Another copy of {rec['title']} is already tracked ({mods[key]['file']})."
            rec = None
        if not rec:
            untracked[jar.name] = {"sha256": hashes["sha256"], "note": note or "Not found on any site Magrathea checks."}
            links = (mcsmodcheck.read_jar(jar) or {}).get("links")
            if links:  # where the jar itself says it comes from: often the quickest way to find out what it is
                untracked[jar.name]["links"] = links
            continue
        mods[key] = {**rec, "file": jar.name, "sha256": hashes["sha256"], "explicit": True, "required_by": [],
                     "uploaded": True}
        known.add(jar.name)
        adopted += 1
        say(f"tracking: {rec['title']} {rec['version']}  ({jar.name}, put in by hand)")
    for name, u in untracked.items():
        say(f"not tracked: {name}: {u['note']}")
    if adopted or untracked != meta.get("untracked", {}):
        if untracked:
            meta["untracked"] = untracked
        else:
            meta.pop("untracked", None)
        save_meta(d, meta)
    return adopted


def cmd_adopt(a) -> int:
    d = inst_dir(a.instance)
    meta = load_meta(d)
    if not meta.get("loader"):
        raise McsError(f"{a.instance} has no mod loader recorded; download a Fabric or Paper jar first")
    if not adopt(d, meta) and not meta.get("untracked"):
        say("nothing new: every jar is already tracked.")
    recheck(d, load_meta(d))
    return 0


# --------------------------------------------------------------------------
# Looking again: has a tracked jar changed since it passed its hash check? (issue #37)
# --------------------------------------------------------------------------
def backfill_modrinth(m: dict, hashes: dict) -> bool:
    """For a Modrinth mod recorded before "checked" existed: is the file on disk the one Modrinth publishes for
    that version? One lookup, once; after that "checked" is set and this is not asked again."""
    try:
        v = api_get("modrinth", f"/version_file/{hashes['sha1']}", {"algorithm": "sha1"})
    except NotFound:
        return False
    return isinstance(v, dict) and v.get("id") == m.get("version_id")


def recheck(d: Path, meta: dict) -> int:
    """Read every tracked jar (and the server jar) again and compare it with the sha256 saved when it was checked.
    A difference is marked "changed" and warned about calmly: the operator may have changed it on purpose.
    Nothing is refused, moved or deleted. Only mcs.json is written. Returns how many have changed."""
    before = json.dumps(meta, sort_keys=True)
    found = 0
    dest = target_dir(d, meta)
    for m in meta.get("mods", {}).values():
        jar = dest / m.get("file", "")
        if not m.get("file") or not jar.is_file() or not m.get("sha256"):
            continue  # a missing file is the mod check's business, not this one's
        hashes = file_hashes(jar)
        if hashes["sha256"] != m["sha256"]:
            m["changed"] = True
            found += 1
            then = ("will stay as it is: you chose to keep your version" if m.get("keep")
                    else "is replaced the next time an update for it is installed")
            warn(f"{m['title']} ({m['file']}) has changed since Magrathea checked it. If you changed or rebuilt it "
                 f"yourself, that is fine. It {then}.")
            continue
        m.pop("changed", None)
        if not m.get("checked") and m.get("source") == "modrinth":
            try:
                if backfill_modrinth(m, hashes):
                    m["checked"] = "sha1"
            except (McsError, KeyError, TypeError) as e:  # Modrinth down: ask again next time
                warn(f"{m['file']}: could not ask Modrinth ({e})")
    jar = d / meta.get("jar", "") if meta.get("jar") else None
    if jar and jar.is_file() and meta.get("jar_sha256"):
        if file_hashes(jar)["sha256"] == meta["jar_sha256"]:
            meta.pop("jar_changed", None)
        else:
            meta["jar_changed"] = True
            found += 1
            warn(f"The server jar ({meta['jar']}) has changed since Magrathea downloaded it. "
                 f"If you replaced it yourself, that is fine.")
    if json.dumps(meta, sort_keys=True) != before:
        save_meta(d, meta)
    return found


def find_mod(mods: dict, query: str) -> str | None:
    """The key of the tracked mod named by its key, slug or title."""
    q = query.lower()
    return next((k for k, m in mods.items() if q in (k.lower(), m.get("slug", "").lower(), m["title"].lower())), None)


def cmd_keep(a) -> int:
    """Leave one mod out of "update" (the operator's own build, say), or put it back."""
    d = inst_dir(a.instance)
    meta = load_meta(d)
    mods = meta.get("mods", {})
    key = find_mod(mods, a.mod)
    if not key:
        raise McsError(f"{a.mod!r} is not tracked; see 'MCSfetch list {a.instance}'")
    if a.off:
        mods[key].pop("keep", None)
        say(f"{mods[key]['title']} is updated again like the rest.")
    else:
        mods[key]["keep"] = True
        say(f"{mods[key]['title']} is kept as it is: updates skip it, including fixes. Turn this off with --off.")
    save_meta(d, meta)
    return 0


def search_rows(query: str, mc: str | None, loader: str | None, source: str = "modrinth",
                limit: int = 10) -> list[dict]:
    """Search Modrinth and/or CurseForge. Each row: source, id, title, downloads,
    description, icon (image URL or ""), url (the project's page, for linking out)."""
    rows: list[dict] = []
    if source in ("modrinth", "both"):
        facets = [["project_type:plugin" if loader in PLUGIN_TYPES else "project_type:mod"],
                  ["server_side:required", "server_side:optional"]]
        if mc and loader != PROXY:  # a proxy's "mc" is Velocity's own version, which Modrinth doesn't list
            facets.append([f"versions:{mc}"])
        if loader:
            facets.append([f"categories:{x}" for x in MR_LOADERS.get(loader, [loader])])
        r = api_get("modrinth", "/search", {"query": query, "limit": limit, "facets": json.dumps(facets)})
        rows += [{"source": "modrinth", "id": h["slug"], "title": h["title"], "downloads": h["downloads"],
                  "description": h["description"], "icon": h.get("icon_url") or "",
                  "url": f"https://modrinth.com/project/{h['slug']}"} for h in r["hits"]]
    if source in ("curseforge", "both"):
        p = {"gameId": CF_GAME_MINECRAFT, "classId": CF_CLASS_MODS, "searchFilter": query,
             "sortField": 2, "sortOrder": "desc", "pageSize": limit}
        if mc:
            p["gameVersion"] = mc
        if loader in CF_LOADERS:
            p["modLoaderType"] = CF_LOADERS[loader]
        try:
            rows += [{"source": "curseforge", "id": str(m["id"]), "title": m["name"],
                      "downloads": m["downloadCount"], "description": m["summary"],
                      "icon": (m.get("logo") or {}).get("thumbnailUrl") or "",
                      "url": (m.get("links") or {}).get("websiteUrl") or ""}
                     for m in api_get("curseforge", "/mods/search", p)["data"]]
        except McsError as e:
            if source == "curseforge":
                raise
            warn(f"skipping CurseForge: {e}")
    return rows


def cmd_search(a) -> int:
    meta = load_meta(inst_dir(a.instance)) if a.instance else {}
    rows = search_rows(a.query, a.mc or meta.get("mc"), a.loader or meta.get("loader"), a.source, a.limit)
    if a.json:
        say(json.dumps(rows))
        return 0
    for r in rows:
        say(f"{r['source']}:{r['id']}  -  {r['title']}  ({r['downloads']:,} downloads)")
        say(f"    {r['description'][:110]}")
    if not rows:
        say("no results")
    return 0


# --------------------------------------------------------------------------
# Players (whitelist / ops) and game ports
# --------------------------------------------------------------------------
PLAYER_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")


def read_prop(d: Path, key: str, default: str = "") -> str:
    p = d / "server.properties"
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip()
    return default


def level_name(d: Path) -> str:
    """The world folder's name, read the way Minecraft reads it: a space at the end of the line is part of the name
    (a folder called "ZARSS " is not "ZARSS"). "world" when the file doesn't say."""
    p = d / "server.properties"
    if not p.is_file():
        return "world"
    return mcsrcon.values(p.read_text(encoding="utf-8", errors="replace")).get("level-name") or "world"


def _dashed(h: str) -> str:
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def offline_uuid(name: str) -> str:
    """The UUID a server with online-mode=false gives a player (name based)."""
    b = bytearray(hashlib.md5(("OfflinePlayer:" + name).encode()).digest())
    b[6] = (b[6] & 0x0F) | 0x30
    b[8] = (b[8] & 0x3F) | 0x80
    return _dashed(b.hex())


def lookup_player(name: str, online: bool) -> tuple[str, str]:
    """-> (uuid, name with the exact capitalisation Mojang has)."""
    if not PLAYER_RE.match(name or ""):
        raise McsError("a Minecraft name is 3-16 letters, numbers or underscores")
    if not online:
        return offline_uuid(name), name
    try:
        r = api_get("mojang-profile", f"/users/profiles/minecraft/{urllib.parse.quote(name)}")
    except ValueError:  # empty body: Mojang's "no such player"
        raise McsError(f"Mojang has no player called {name!r}. Check the spelling.") from None
    except McsError as e:
        if "HTTP 404" in str(e) or "HTTP 204" in str(e):
            raise McsError(f"Mojang has no player called {name!r}. Check the spelling.") from None
        raise
    if not isinstance(r, dict) or not re.fullmatch(r"[0-9a-fA-F]{32}", str(r.get("id", ""))):
        raise McsError(f"Mojang has no player called {name!r}. Check the spelling.")
    return _dashed(r["id"].lower()), str(r.get("name") or name)


UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
NO_SUCH_UUID = "Mojang has no player with that UUID. Check it, or search by name."


def lookup_uuid(uuid: str) -> tuple[str, str]:
    """A UUID -> (dashed uuid, the name that account has now). Only for online-mode servers: an offline server
    makes its own UUIDs from names, so a Mojang UUID means nothing there."""
    if not UUID_RE.match(uuid or ""):
        raise McsError("a UUID is 32 letters a-f and numbers, with or without dashes")
    plain = uuid.replace("-", "").lower()
    prof = _session_profile(plain)
    if not prof:
        raise McsError(NO_SUCH_UUID)
    return _dashed(plain), str(prof.get("name") or "")


def _session_profile(plain: str) -> dict | None:
    """Mojang's session profile for a UUID (no dashes): name and textures. None when there is no such player."""
    try:
        r = api_get("mojang-session", f"/session/minecraft/profile/{plain}")
    except ValueError:  # empty body: no such player
        return None
    except NotFound:
        return None
    if not isinstance(r, dict) or str(r.get("id", "")).lower() != plain or not PLAYER_RE.match(str(r.get("name", ""))):
        return None
    return r


SKIN_CACHE = 3600  # seconds a looked-up skin is reused, so opening the players list again does not ask Mojang again
SKIN_MAX = 64 << 10  # a skin is a 64 x 64 picture, a few KB; anything bigger is not a skin
SKIN_URL_RE = re.compile(r"^https?://textures\.minecraft\.net/texture/([0-9a-f]{16,128})$")
_skins: dict[str, tuple[float, dict]] = {}


def player_skin(uuid: str) -> dict:
    """-> {"uuid", "name", "png": bytes or None, "slim": bool} for an online player.
    png is None when the player uses a default skin (Mojang sends no picture for those).
    Only two hosts are ever asked, both Mojang's, and the picture's address must be on the texture host."""
    if not UUID_RE.match(uuid or ""):
        raise McsError("a UUID is 32 letters a-f and numbers, with or without dashes")
    plain = uuid.replace("-", "").lower()
    hit = _skins.get(plain)
    if hit and time.monotonic() - hit[0] < SKIN_CACHE:
        return hit[1]
    prof = _session_profile(plain)
    if not prof:
        raise McsError(NO_SUCH_UUID)
    out = {"uuid": _dashed(plain), "name": prof["name"], "png": None, "slim": False}
    textures = {}
    for p in prof.get("properties") or []:
        if isinstance(p, dict) and p.get("name") == "textures":
            try:
                textures = json.loads(base64.b64decode(str(p.get("value", ""))))
            except (ValueError, TypeError):
                textures = {}
    skin = (textures.get("textures") or {}).get("SKIN") if isinstance(textures, dict) else None
    if isinstance(skin, dict):
        m = SKIN_URL_RE.match(str(skin.get("url", "")))
        if m:  # Mojang still writes http:// here; ask for the same picture over https
            out["png"] = _skin_png(f"https://textures.minecraft.net/texture/{m.group(1)}")
            out["slim"] = (skin.get("metadata") or {}).get("model") == "slim"
    if len(_skins) > 500:  # a small server never gets near this; it only stops the memory growing for ever
        _skins.clear()
    _skins[plain] = (time.monotonic(), out)
    return out


def _skin_png(url: str) -> bytes | None:
    """Fetch a skin picture. Kept only if it is a PNG the size of a skin (64 x 64, or 64 x 32 for old ones)."""
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/png"})
    try:
        with _opener.open(req, timeout=30) as r:
            data = r.read(SKIN_MAX + 1)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None  # the face is a nice-to-have: the name and UUID still show
    if len(data) > SKIN_MAX or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return data if (width, height) in ((64, 64), (64, 32)) else None


def _load_list(path: Path) -> list:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "[]")
    except ValueError:
        raise McsError(f"{path.name} is not valid JSON; fix or delete it first") from None
    return data if isinstance(data, list) else []


def real_accounts(d: Path) -> bool:
    """Does this server know players by their real Mojang accounts? Yes with online-mode on, and also behind a
    Velocity proxy with forwarding (#108): the proxy checks players with Mojang and hands each server the real UUID,
    so a backend's online-mode=false does not mean offline UUIDs there. Plain offline servers: names only."""
    return read_prop(d, "online-mode", "true").lower() != "false" or mcsrcon.forwarding_on(d)


def find_player(query: str, online: bool) -> tuple[str, str]:
    """A name or a UUID, as typed in the players panel -> (dashed uuid, exact name)."""
    query = (query or "").strip()
    if UUID_RE.match(query):
        if not online:
            raise McsError("This server has online-mode off, so it knows players by name only. Type the name.")
        return lookup_uuid(query)
    return lookup_player(query, online)


def check_expected(uuid: str, expect: str | None) -> None:
    """The panel shows a player before adding them and sends back the UUID it showed. If the name now points at
    someone else (a renamed account, a typo fixed in between), stop rather than add a stranger."""
    if expect and uuid.replace("-", "").lower() != expect.replace("-", "").lower():
        raise McsError("That name now belongs to a different player than the one shown. Look it up again.")


def add_player(d: Path, name: str, op: bool = False, expect: str | None = None) -> dict:
    """Whitelist a player (and optionally make them an operator). Works with the
    server stopped; a running server needs 'whitelist reload' / a restart.
    expect: the UUID the person saw before pressing Add (see check_expected)."""
    online = real_accounts(d)
    uuid, exact = lookup_player(name, online)
    check_expected(uuid, expect)
    wl = _load_list(d / "whitelist.json")
    if not any(e.get("uuid") == uuid for e in wl):
        wl.append({"uuid": uuid, "name": exact})
        write_atomic(d / "whitelist.json", json.dumps(wl, indent=2) + "\n")
    if op:
        ops = _load_list(d / "ops.json")
        if not any(e.get("uuid") == uuid for e in ops):
            ops.append({"uuid": uuid, "name": exact, "level": 4, "bypassesPlayerLimit": False})
            write_atomic(d / "ops.json", json.dumps(ops, indent=2) + "\n")
    for f in ("whitelist.json", "ops.json"):
        if (d / f).exists():
            os.chmod(d / f, 0o660)
    return {"name": exact, "uuid": uuid, "op": op, "online": online}


def list_players(d: Path) -> list[dict]:
    """Who is on the whitelist, with an op mark, read from the server's own files. Ops are listed too even when
    they are not on the whitelist, because an operator can join a whitelisted server anyway."""
    out: dict[str, dict] = {}
    for e in _load_list(d / "whitelist.json"):
        if isinstance(e, dict) and UUID_RE.match(str(e.get("uuid", ""))):
            out[e["uuid"].lower()] = {"uuid": e["uuid"].lower(), "name": str(e.get("name", ""))[:16], "op": False,
                                      "listed": True}
    for e in _load_list(d / "ops.json"):
        if isinstance(e, dict) and UUID_RE.match(str(e.get("uuid", ""))):
            row = out.setdefault(e["uuid"].lower(), {"uuid": e["uuid"].lower(), "name": str(e.get("name", ""))[:16],
                                                     "listed": False})
            row["op"] = True
    return sorted(out.values(), key=lambda r: r["name"].lower())


def remove_player(d: Path, uuid: str) -> dict:
    """Take a player off the whitelist AND the operator list (an op can join a whitelisted server anyway, so
    leaving them op would not keep them out). Server stopped; a running one is told through its console."""
    uuid = uuid.lower()
    gone = None
    for f in ("whitelist.json", "ops.json"):
        rows = _load_list(d / f)
        keep = [e for e in rows if not (isinstance(e, dict) and str(e.get("uuid", "")).lower() == uuid)]
        if len(keep) != len(rows):
            gone = gone or next(e for e in rows if isinstance(e, dict) and str(e.get("uuid", "")).lower() == uuid)
            write_atomic(d / f, json.dumps(keep, indent=2) + "\n")
            os.chmod(d / f, 0o660)
    if not gone:
        raise McsError("that player is not on the whitelist or the operator list")
    return {"uuid": uuid, "name": str(gone.get("name", ""))}


def used_ports(skip: str | None = None) -> dict[int, str]:
    out: dict[int, str] = {}
    if INSTANCES.is_dir():
        for d in sorted(INSTANCES.iterdir()):
            # NAME_RE keeps out the hidden restore-staging folder, which is not a server
            if d.is_dir() and NAME_RE.match(d.name) and d.name != skip:
                port = game_port(d)
                if port:
                    out[port] = d.name
    return out


def suggest_port(skip: str | None = None) -> int:
    used = used_ports(skip)  # skip: a server being created already has a folder with the template's port
    p = 25565
    while p in used:
        p += 1
    return p


def check_port(port: int, skip: str | None = None) -> int:
    if not 1024 <= port <= 65535:
        raise McsError("the game port must be between 1024 and 65535")
    other = used_ports(skip).get(port)
    if other:
        raise McsError(f"port {port} is already used by {other!r}; every server needs its own port")
    return port


def online_mode_warning() -> str:
    return ("online-mode=false: the server does not check players against Mojang. Anyone can join "
            "as any name, including an operator's. Only use it behind a trusted proxy or on purpose.")


def cmd_player(a) -> int:
    d = inst_dir(a.instance)
    r = add_player(d, a.name, op=a.op)
    say(f"whitelisted {r['name']} ({r['uuid']})" + (" and made them an operator" if r["op"] else ""))
    if not r["online"]:
        warn(online_mode_warning())
    say("If the server is running, apply it with:  whitelist reload  (console) or restart it.")
    return 0


def cmd_proxy(a) -> int:
    d, note = make_proxy(a.instance, a.port)
    say(f"made {d}: a Velocity proxy on port {a.port}. Next: MCSfetch jar {a.instance} --type velocity")
    if note:
        warn(note)
    return 0


def cmd_port(a) -> int:
    say(str(suggest_port(a.skip)))
    return 0


def cmd_setup(a) -> int:
    d = inst_dir(a.instance)
    port = check_port(a.port, skip=a.instance)
    set_prop(d, "server-port", str(port))
    say(f"{a.instance} will use game port {port}")
    return 0


def set_prop(d: Path, key: str, value: str) -> None:
    p = d / "server.properties"
    lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
    for i, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    write_atomic(p, "\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="MCSfetch", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("versions", help="list Minecraft versions for a server type (Velocity: its own versions)")
    s.add_argument("type", choices=JAR_TYPES)
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--json", action="store_true")
    s.add_argument("--experimental", action="store_true", help="snapshots and pre-releases too (test servers only)")
    s.set_defaults(fn=cmd_versions)

    s = sub.add_parser("newer", help="is there a newer Minecraft version or server build? (changes nothing)")
    s.add_argument("instance")
    s.set_defaults(fn=cmd_newer)

    s = sub.add_parser("jar", help="download a server jar into an instance")
    s.add_argument("instance")
    s.add_argument("--type", choices=JAR_TYPES, required=True)
    s.add_argument("--mc", default="latest", help="Minecraft version, or Velocity's own (default: latest release)")
    s.add_argument("--experimental", action="store_true",
                   help="allow Paper, Folia and Velocity test builds and Fabric test loaders (test servers only)")
    s.add_argument("-n", "--dry-run", action="store_true")
    s.set_defaults(fn=cmd_jar)

    s = sub.add_parser("record", help="note what a server already runs, without downloading anything")
    s.add_argument("instance")
    s.add_argument("--type", choices=JAR_TYPES, required=True)
    s.add_argument("--mc", required=True, help="the Minecraft version it runs")
    s.set_defaults(fn=cmd_record)

    def ctx_args(sp, instance_optional=False):
        sp.add_argument("instance", nargs="?" if instance_optional else None)
        sp.add_argument("--mc", help="Minecraft version (default: the instance's)")
        sp.add_argument("--loader", choices=sorted(MR_LOADERS), help="mod loader (default: the instance's)")

    s = sub.add_parser("search", help="search Modrinth / CurseForge")
    s.add_argument("query")
    s.add_argument("--instance", help="filter by this instance's version and loader")
    s.add_argument("--mc")
    s.add_argument("--loader", choices=sorted(MR_LOADERS))
    s.add_argument("--source", choices=("modrinth", "curseforge", "both"), default="modrinth")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("add", help="install mods/plugins and their required dependencies")
    ctx_args(s)
    s.add_argument("mods", nargs="+", help="[modrinth:|curseforge:]slug-or-id, or direct:geyser, direct:floodgate, "
                   "direct:viaversion, direct:viabackwards (from their makers' own downloads)")
    s.add_argument("--source", choices=("modrinth", "curseforge", "direct"), default="modrinth")
    s.add_argument("--no-deps", action="store_true")
    s.add_argument("--allow-beta", action="store_true", help="allow test builds (for ViaVersion/ViaBackwards: "
                   "Hangar's Snapshot builds, when they are newer than the latest release)")
    s.add_argument("-n", "--dry-run", action="store_true")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("needs", help="install the mods one mod needs, as the site it came from lists them")
    s.add_argument("instance")
    s.add_argument("mod", help="its jar file name, slug, title or modrinth:/curseforge: key")
    s.add_argument("--allow-beta", action="store_true")
    s.add_argument("-n", "--dry-run", action="store_true")
    s.set_defaults(fn=cmd_needs)

    s = sub.add_parser("update", help="check for newer versions of installed mods")
    ctx_args(s)
    s.add_argument("--apply", action="store_true", help="install the updates (default: just show them)")
    s.add_argument("--allow-beta", action="store_true")
    s.set_defaults(fn=cmd_update)

    s = sub.add_parser("adopt", help="start tracking jars that were put in by hand, if a site recognises them")
    s.add_argument("instance")
    s.set_defaults(fn=cmd_adopt)

    s = sub.add_parser("keep", help="leave a mod you changed yourself out of updates")
    s.add_argument("instance")
    s.add_argument("mod", help="slug, title or modrinth:/curseforge: key")
    s.add_argument("--off", action="store_true", help="update it again like the rest")
    s.set_defaults(fn=cmd_keep)

    s = sub.add_parser("list", help="show tracked mods")
    s.add_argument("instance")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("remove", help="remove a tracked mod")
    s.add_argument("instance")
    s.add_argument("mod", help="slug, title or modrinth:/curseforge: key")
    s.add_argument("--prune", action="store_true", help="also remove dependencies nothing else needs")
    s.add_argument("--force", action="store_true", help="remove even if other mods require it")
    s.add_argument("-n", "--dry-run", action="store_true")
    s.set_defaults(fn=cmd_remove)

    s = sub.add_parser("player", help="whitelist a player (and optionally make them an operator)")
    s.add_argument("instance")
    s.add_argument("name", help="Minecraft player name")
    s.add_argument("--op", action="store_true", help="also make them an operator")
    s.set_defaults(fn=cmd_player)

    s = sub.add_parser("proxy", help="make a new, empty Velocity proxy (no EULA, world or server.properties)")
    s.add_argument("instance")
    s.add_argument("--port", type=int, default=PROXY_PORT, help=f"the port players connect to (default {PROXY_PORT})")
    s.set_defaults(fn=cmd_proxy)

    s = sub.add_parser("port", help="print the next free game port")
    s.add_argument("--skip", help="ignore this instance (the one being created)")
    s.set_defaults(fn=cmd_port)

    s = sub.add_parser("setup", help="set an instance's game port")
    s.add_argument("instance")
    s.add_argument("--port", type=int, required=True)
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("settings", help="have the server jar complete server.properties (before the world exists)")
    s.add_argument("instance")
    s.add_argument("--check", metavar="JAR", help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_settings)

    a = p.parse_args(argv)
    try:
        return a.fn(a) or 0
    except McsError as e:
        print(f"MCSfetch: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
