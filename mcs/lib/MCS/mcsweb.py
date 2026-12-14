#!/usr/bin/env python3
"""MCSweb - local web interface for MCS. Python 3 standard library only.

  server list with start/stop/restart, live console, command box,
  settings forms (service.conf, server.properties), jar + mod management
  (through mcsfetch), uploads, backups, create new server.

Security model
  * Listens on 127.0.0.1 only unless you pass --listen. There is no TLS, so
    for phone/remote access put it behind Tailscale or a reverse proxy.
  * Every API call needs a session cookie, obtained by pasting an access key
    on the login page. Each person gets their own key, made ONLY from the
    terminal on the server (sudo MCSkey add <name>); keys are stored hashed in a
    root-owned file this service can only read. Actions go to the journal under the key's label.
  * Host header and Origin are checked (DNS-rebinding / CSRF), state-changing
    calls need an X-MCS header, cookies are HttpOnly + SameSite=Strict.
  * Runs as the minecraft user. systemctl access is limited by a polkit rule
    to MCS@*.service / MCS@*.socket, so it can never touch other units.
  * Never scrapes or embeds Modrinth/CurseForge pages: it only uses their
    APIs and links out to the project page.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import glob
import hashlib
import hmac
import http.server
import json
import mimetypes
import os
import re
import secrets
import select
import shutil
import signal
import socketserver
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
import mcsbackup as mb  # noqa: E402
import mcsfetch as mf  # noqa: E402
import mcsrcon as mr  # noqa: E402
import mcsmodcheck as modcheck  # noqa: E402
import mcsrelease as release  # noqa: E402
import mcseula as eula  # noqa: E402
import mcsmachine as machine  # noqa: E402
import mcsdelete as md  # noqa: E402
import mcsvelocity as velo  # noqa: E402

HOME, INSTANCES = mf.HOME, mf.INSTANCES
WEB = LIB / "web"
BACKUPS = HOME / "backups" / "instance"
CONF_DIR = HOME / ".config" / "MCS"
OLD_TOKEN_FILE = CONF_DIR / "web.token"  # pre-keys single token; deleted on start
# Keys are root-owned and only READABLE here: the web service (and so a mod, which runs as
# the same user) can check a key but cannot add or revoke one. Managed by MCSkey (sudo).
KEYS_FILE = mf.mcspaths.CONF_DIR / "keys.json"
# Settings changed from the web page. In the data folder, so a reinstall keeps them.
WEB_SETTINGS = CONF_DIR / "web.json"
# release_check: ask GitHub once a day whether a new Magrathea is out (#52).
# eula_check: look once a day whether Mojang changed the EULA text (#26). eula_say: also tell players in game (off).
# player_skins: show players' skins in the players panel, fetched from Mojang by this program (#54).
WEB_DEFAULTS = {"release_check": True, "eula_check": True, "eula_say": False, "player_skins": True}
ORIG_ERR = sys.stderr

SESSION_SECONDS = 12 * 3600
MAX_UPLOAD = 1 << 30  # 1 GiB
MAX_JSON = 1 << 20
SESSIONS: dict[str, tuple[float, str]] = {}  # session id -> (expiry, key id)
FAILS: dict[str, list[float]] = {}  # client ip -> times of recent bad logins
MAX_FAILS, FAIL_WINDOW = 10, 600
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
CSP = ("default-src 'self'; img-src 'self' data: https://cdn.modrinth.com https://media.forgecdn.net "
       "https://*.forgecdn.net; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

UPLOAD_DIRS = {"root": ("", {".jar"}), "mods": ("mods", {".jar"}), "plugins": ("plugins", {".jar"}),
               "config": ("config", {".json", ".json5", ".toml", ".yml", ".yaml", ".properties", ".txt", ".cfg", ".conf"})}
SERVICE_FIELDS = ("SERVER", "JAVA_HOME", "RAM", "ARGS", "TIMER", "SIGNOFF", "SAVEnX")
PROP_KEY = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


def log(msg: str) -> None:
    print(f"[MCSweb] {msg}", file=ORIG_ERR, flush=True)


class ApiError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def content_length(headers, limit: int, too_large: str) -> int:
    """The size of a request body, checked before any of it is read."""
    text = headers.get("Content-Length", "0").strip()
    # Digits only. int() alone also takes "-1", and read(-1) reads for as long as the sender keeps sending.
    if not re.fullmatch(r"[0-9]+", text):
        raise ApiError(400, "bad Content-Length")
    text = text.lstrip("0") or "0"
    # Compare how long the numbers are first: int() itself fails on thousands of digits.
    if len(text) > len(str(limit)) or int(text) > limit:
        raise ApiError(413, too_large)
    return int(text)


# --------------------------------------------------------------------------
# Access keys (one per person) and the audit log
# --------------------------------------------------------------------------
_KEYS_CACHE: tuple[tuple[int, int], list] = ((0, 0), [])


def load_keys() -> list[dict]:
    """Keys on disk, re-read whenever the file changes so revokes bite at once."""
    global _KEYS_CACHE
    try:
        st = KEYS_FILE.stat()
    except OSError:
        return []
    sig = (st.st_mtime_ns, st.st_size)
    if _KEYS_CACHE[0] != sig:
        try:
            data = json.loads(KEYS_FILE.read_text())["keys"]
        except (OSError, ValueError, KeyError, TypeError):
            data = []
        _KEYS_CACHE = (sig, data)
    return _KEYS_CACHE[1]


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def find_key(given: str) -> dict | None:
    """Match 'id.secret' against the stored hashes (constant-time compare)."""
    kid, _, secret = given.partition(".")
    found = None
    for k in load_keys():
        if k.get("id") == kid and hmac.compare_digest(k.get("hash", ""), _hash(secret)):
            found = k
    return found


def key_by_id(kid: str) -> dict | None:
    return next((k for k in load_keys() if k.get("id") == kid), None)


def audit(who: str, ip: str, what: str, detail: str = "") -> None:
    """One JSON line per event, into the journal of this service (read with: sudo MCSkey audit).
    The journal is not writable by the minecraft user, so nobody who can only act as that
    user (a mod, a helper in the group) can edit or erase it. Never put secrets in detail."""
    line = json.dumps({"time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                       "key": who, "ip": ip, "what": what, "detail": detail[:300]})
    print(f"[MCSweb audit] {line}", file=ORIG_ERR, flush=True)


# --------------------------------------------------------------------------
# Instances / systemd
# --------------------------------------------------------------------------
def inst(name: str) -> Path:
    if not mf.NAME_RE.match(name or ""):
        raise ApiError(400, "invalid server name")
    d = INSTANCES / name
    if not d.is_dir():
        raise ApiError(404, f"no server called {name}")
    return d


def instance_names() -> list[str]:
    if not INSTANCES.is_dir():
        return []
    return sorted(p.name for p in INSTANCES.iterdir() if p.is_dir() and mf.NAME_RE.match(p.name))


def run(cmd: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def read_conf(d: Path) -> dict:
    out: dict[str, str] = {}
    p = d / "service.conf"
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
            if m and m.group(1) not in out:
                out[m.group(1)] = m.group(2)
    return out


# Remote control settings: shown but not changeable here (MCSrcon on the server), passwords hidden.
SECRET_PROPS = ("rcon.password", "management-server-secret", "management-server-tls-keystore-password")
# Line breaks Python knows but a form field should never carry; they would split a settings line.
CONTROL_CHARS = r"[\x00-\x1f\x7f\x85\u2028\u2029]"


def remote_key(key: str) -> bool:
    k = key.strip()
    return k == "enable-rcon" or k.startswith(("rcon.", "management-server-"))


def read_props(d: Path) -> list[dict]:
    p = d / "server.properties"
    items = []
    if p.is_file():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                item = {"key": k, "value": v}
                if remote_key(k):
                    item["locked"] = True
                    if k in SECRET_PROPS and v:
                        item["value"] = "(hidden)"
                items.append(item)
    return items


def server_port(d: Path) -> int | None:
    """server-port for a game server, bind in velocity.toml for a proxy. None: a proxy whose port can't be read."""
    return mf.game_port(d)


def unit_states(names: list[str]) -> dict[str, dict]:
    if not names:
        return {}
    props = ["Id", "ActiveState", "SubState", "MainPID", "UnitFileState", "NRestarts", "Result",
             "StatusText", "MemoryCurrent", "ActiveEnterTimestamp", "ExecMainCode", "ExecMainStatus",
             "InactiveExitTimestampMonotonic", "ExecMainStartTimestampMonotonic"]
    cmd = ["systemctl", "show"] + [x for p in props for x in ("-p", p)] + [f"MCS@{n}.service" for n in names]
    r = run(cmd)
    states: dict[str, dict] = {}
    for block in r.stdout.strip().split("\n\n"):
        kv = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        uid = kv.get("Id", "")
        m = re.match(r"^MCS@(.+)\.service$", uid)
        if m:
            states[m.group(1)] = kv
    return states


ICON_MAX = 64 * 1024  # a 64 x 64 PNG is a few kB; anything this big is not a server icon


def read_icon(d: Path) -> tuple[bytes, int] | None:
    """Gives: server-icon.png from a server's folder and its change time, or None if it is missing or not a real
    64 x 64 PNG (#63). Only that one name, fixed here; never a link (O_NOFOLLOW), only a plain file, at most 64 KB.
    The PNG check reads the file's own header: the 8-byte signature, then the IHDR chunk with width and height."""
    try:
        fd = os.open(d / "server-icon.png", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > ICON_MAX:
            return None
        data = os.read(fd, ICON_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > ICON_MAX or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    if int.from_bytes(data[16:20], "big") != 64 or int.from_bytes(data[20:24], "big") != 64:
        return None
    return data, int(st.st_mtime)


RUN_ID = re.compile(r"[0-9a-f]{32}")


def runs(d: Path) -> list[tuple[str, int]]:
    """Gives: the server's last two runs as (systemd invocation id, start time), oldest first, from the .mcs-runs file
    MCS-run writes at each start (#101). Lines that aren't a 32-hex id and a number are skipped. The file is in the
    server's folder, so a mod could write it: the ids are only ever used together with a check that each journal line
    belongs to this server's unit (journal_lines), so a planted id can't show another program's log."""
    out = []
    try:
        text = (d / ".mcs-runs").read_text(encoding="ascii", errors="replace")[:4096]
    except OSError:
        return []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and RUN_ID.fullmatch(parts[0]) and parts[1].isdigit():
            out.append((parts[0], int(parts[1])))
    return out[-2:]


def journal_args(name: str, run_id: str | None) -> list[str]:
    """The journalctl matches for one server: one run of it when the id is known (the game's own lines carry
    _SYSTEMD_INVOCATION_ID, systemd's lines about the unit carry INVOCATION_ID), else every run, as before #101."""
    if run_id:
        return ["-o", "json", "--output-fields=MESSAGE,_SYSTEMD_UNIT,UNIT",
                f"_SYSTEMD_INVOCATION_ID={run_id}", "+", f"INVOCATION_ID={run_id}"]
    return ["-u", f"MCS@{name}.service", "-o", "json", "--output-fields=MESSAGE,_SYSTEMD_UNIT,UNIT"]


def journal_text(raw: bytes, name: str) -> str | None:
    """Gives: the message of one journal line (JSON), or None if it isn't this server's unit's."""
    try:
        e = json.loads(raw)
    except ValueError:
        return None
    unit = f"MCS@{name}.service"
    if e.get("_SYSTEMD_UNIT") != unit and e.get("UNIT") != unit:
        return None
    msg = e.get("MESSAGE")
    if isinstance(msg, list):  # the journal gives text that isn't UTF-8 as a list of byte values
        msg = bytes(x for x in msg if isinstance(x, int) and 0 <= x < 256).decode("utf-8", "replace")
    return msg if isinstance(msg, str) else None


def last_run(name: str, n: int = 200) -> dict:
    """The tail of the run before the newest one, for the console's "Last run" button (#101)."""
    r = runs(INSTANCES / name)
    if len(r) < 2:
        return {"lines": [], "started": None}
    out = subprocess.run(["journalctl", "--no-pager", "-n", str(n)] + journal_args(name, r[0][0]),
                         capture_output=True, timeout=20)  # bytes: the journal's text is not always UTF-8
    lines = [t for raw in out.stdout.splitlines() if (t := journal_text(raw, name)) is not None]
    return {"lines": [ANSI.sub(b"", t.encode()).decode("utf-8", "replace").replace("\r", "") for t in lines],
            "started": r[0][1]}


def ended_line(d: Path) -> tuple[str, str] | None:
    """Gives: how the server's newest run ended, as (ExecMainCode, ExecMainStatus) in systemctl show's numbers, from the
    .mcs-ended line MCS-ended writes after each stop (#48); None if there is none for the newest run. systemd itself
    forgets this as soon as a normally stopped server's unit is unloaded, so the file is what's left to read."""
    try:
        parts = (d / ".mcs-ended").read_text(encoding="ascii", errors="replace")[:200].split()
    except OSError:
        return None
    r = runs(d)
    if len(parts) != 4 or not r or parts[0] != r[-1][0]:  # an older run's line says nothing about this one
        return None
    code = {"exited": "1", "killed": "2", "dumped": "3"}.get(parts[2])
    status = parts[3]
    if code and not status.isdigit():  # a signal by name, as systemd gives it: TERM, KILL...
        try:
            status = str(signal.Signals["SIG" + status].value)
        except KeyError:
            return None
    return (code, status) if code else None


def run_before_failed(d: Path) -> bool:
    """Did the run before the newest one end badly (a crash, an error code, a kill)? From the .mcs-ended line, which
    MCS-ended writes when a run ends: it's about the run before only while its id is the second-newest in .mcs-runs.
    The page uses it beside systemd's NRestarts, which not every systemd counts the same way (Debian 13's systemd 257
    left it at 0 after a crash restart in testing)."""
    r = runs(d)
    if len(r) < 2:
        return False
    try:
        parts = (d / ".mcs-ended").read_text(encoding="ascii", errors="replace")[:200].split()
    except OSError:
        return False
    return len(parts) == 4 and parts[0] == r[-2][0] and parts[1] != "success"


def restarts_of(d: Path, st: dict) -> int:
    """Gives: how many times the server restarted itself after a crash since it was last started by hand (systemd's
    NRestarts), or 1 when systemd says 0 but the run before this one ended badly (run_before_failed). 0 when stopped."""
    if st.get("ActiveState") not in ("active", "activating"):
        return 0
    n = int(st["NRestarts"]) if st.get("NRestarts", "").isdigit() else 0
    return n or (1 if run_before_failed(d) else 0)


def how_it_ended(st: dict, d: Path | None = None) -> str:
    """Gives: how the server's main process last ended (#48): "clean" (it exited by itself with 0, as the game does
    after "stop", so the world was saved), "exit:<code>" (it exited with an error code), "signal:<NAME>" (it was killed
    or forced to stop), or "" while it runs or when that isn't known. Read from the server's .mcs-ended (ended_line),
    else from systemd's own fields while it still has them (a failed unit keeps them). Result= alone is not enough:
    the unit counts SIGTERM as success (SuccessExitStatus), but a server stopped that way did not stop cleanly."""
    if st.get("ActiveState") in ("active", "activating", "reloading"):
        return ""
    code, status = (d and ended_line(d)) or (st.get("ExecMainCode", ""), st.get("ExecMainStatus", ""))
    if not (code.isdigit() and status.isdigit()):
        return ""
    sig = None
    if code == "1":  # CLD_EXITED: it exited by itself
        if status == "0":
            return "clean"
        if not 129 <= int(status) <= 159:
            return f"exit:{status}"
        sig = int(status) - 128  # Java, and the wrapper passing on its code, exit with 128 + the signal's number
    elif code in ("2", "3"):  # CLD_KILLED, CLD_DUMPED: a signal ended it
        sig = int(status)
    if sig is None:
        return ""
    try:
        return "signal:" + signal.Signals(sig).name.removeprefix("SIG")
    except ValueError:
        return f"signal:{sig}"


def starting_for(st: dict) -> int | None:
    """Gives: seconds since a server that is still starting began, or None if it isn't starting. systemd's monotonic
    clock is the same one Python's time.monotonic() reads on Linux, so no dates or zones are parsed.
    Counted from when this run's java started (ExecMainStartTimestamp). The older InactiveExitTimestamp is only the
    fallback: a server that crashed and is being restarted never passes through "inactive", so that one still holds
    the time of the first start, hours ago (#96). The 10 seconds between a crash and the restart (SubState
    auto-restart) are not "starting" either."""
    if st.get("ActiveState") != "activating" or st.get("SubState", "").startswith("auto-restart"):
        return None
    mono = st.get("ExecMainStartTimestampMonotonic", "")
    if not mono.isdigit() or mono == "0":
        mono = st.get("InactiveExitTimestampMonotonic", "")
    if not mono.isdigit() or mono == "0":
        return None
    return max(0, int(time.monotonic() - int(mono) / 1e6))


PLAYERS_EVERY = 30  # seconds between asking a running server how many are on, as the players panel did
_players: dict[str, tuple[float, int | None]] = {}  # server -> (when asked, how many on)
_players_asking: set[str] = set()


def players_now(name: str, running: bool) -> int | None:
    """Gives: how many players a running server had on at the last ask, or None (stopped, not asked yet, or it doesn't
    answer status pings). Asking takes up to a few seconds, so it happens in the background, at most every 30 seconds,
    and the server list never waits for it."""
    if not running:
        _players.pop(name, None)
        return None
    when, count = _players.get(name, (0.0, None))
    if time.time() - when > PLAYERS_EVERY and name not in _players_asking:
        _players_asking.add(name)

        def ask() -> None:
            try:
                _players[name] = (time.time(), mb.players_online(name))
            finally:
                _players_asking.discard(name)
        threading.Thread(target=ask, daemon=True).start()
    return count


def describe(name: str, st: dict | None = None) -> dict:
    d = INSTANCES / name
    meta = mf.load_meta(d)
    conf = read_conf(d)
    st = st or unit_states([name]).get(name, {})
    mem = st.get("MemoryCurrent", "")
    return {"name": name, "type": meta.get("type", ""), "mc": meta.get("mc", ""), "loader": meta.get("loader", ""),
            "state": st.get("ActiveState", "unknown"), "sub": st.get("SubState", ""),
            "result": st.get("Result", ""), "status_text": st.get("StatusText", ""),
            "enabled": st.get("UnitFileState", "") == "enabled", "pid": int(st.get("MainPID", "0") or 0),
            "memory": int(mem) if mem.isdigit() else None, "since": st.get("ActiveEnterTimestamp", ""),
            "restarts": restarts_of(d, st), "port": server_port(d), "proxy": mf.is_proxy(meta),
            "ended": how_it_ended(st, d), "starting_for": starting_for(st),
            "run": (r[-1][0][:8] if (r := runs(d)) else ""), "run_started": r[-1][1] if r else None,
            "has_last_run": len(r) > 1,
            "online": players_now(name, st.get("ActiveState") == "active"), "max_players": mf.read_prop(d, "max-players", ""),
            "jar": conf.get("SERVER", ""), "configured": conf.get("SERVER", "NULL") not in ("", "NULL"),
            "icon": icon[1] if (icon := read_icon(d)) else None}  # the icon's change time, so the page asks again when it changes


def list_jdks() -> list[str]:
    return sorted(os.path.dirname(os.path.dirname(p)) for p in
                  glob.glob("/usr/lib/jvm/*/bin/java") if os.access(p, os.X_OK))


def fifo_path(name: str) -> str:
    return f"/run/MCS@{name}.stdin"


def send_console(name: str, text: str) -> None:
    text = text.strip()
    if not text or len(text) > 1000 or re.search(r"[\x00-\x1f\x7f]", text):
        raise ApiError(400, "command must be a single line of printable text")
    path = fifo_path(name)
    try:
        if not stat.S_ISFIFO(os.stat(path).st_mode):
            raise ApiError(409, "console is not available")
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ApiError(409, "the server is not running (no console)") from None
    except OSError as e:
        raise ApiError(409, f"cannot open console: {e.strerror}") from None
    try:
        os.write(fd, (text + "\n").encode())
    finally:
        os.close(fd)


def unit_action(name: str, action: str) -> None:
    d = inst(name)
    if action not in ("start", "stop", "restart"):
        raise ApiError(400, "unknown action")
    if action in ("start", "restart") and read_conf(d).get("SERVER", "NULL") in ("", "NULL"):
        raise ApiError(400, "no server jar is set yet: download or upload one in the Mods tab, then pick it in Settings")
    run(["systemctl", "reset-failed", f"MCS@{name}.service", f"MCS@{name}.socket"])
    r = run(["systemctl", "--no-block", action, f"MCS@{name}.service"])
    if r.returncode != 0:
        raise ApiError(500, mb.systemctl_error(r))


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
def _no_constant(name: str):
    raise ValueError(name)


def values_object(body: dict) -> dict:
    """The 'values' of a settings request must be an object: a string or a list is a 400, not a 500."""
    values = body.get("values", {})
    if not isinstance(values, dict):
        raise ApiError(400, "values must be an object")
    return values


def validate_service(values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if k not in SERVICE_FIELDS:
            raise ApiError(400, f"unknown setting {k}")
        if not isinstance(v, str) or re.search(CONTROL_CHARS, v) or len(v) > 4000:
            raise ApiError(400, f"{k}: single line of text, please")
        v = v.strip()
        if k == "SERVER":
            try:
                mf.safe_name(v)
            except mf.McsError:
                raise ApiError(400, "SERVER must be a .jar file name in the server folder") from None
        elif k == "JAVA_HOME":
            if not os.access(os.path.join(v, "bin", "java"), os.X_OK):
                raise ApiError(400, f"JAVA_HOME: {v} has no bin/java")
        elif k == "RAM":
            if not re.fullmatch(r"(-X(?:mx|ms|mn|ss)\d+[kKmMgG]\s*)+", v):
                raise ApiError(400, "RAM must look like: -Xmx4G -Xms4G")
        elif k == "ARGS":
            if any(not t.startswith("-") for t in v.split()):
                raise ApiError(400, "every Java argument must start with -")
        elif k == "TIMER":
            if not v.isdigit() or not 0 <= int(v) <= 300:
                raise ApiError(400, "TIMER must be 0-300 seconds")
        out[k] = v
    return out


def save_properties(d: Path, updates: dict) -> None:
    for k, v in updates.items():
        if not PROP_KEY.match(k) or not isinstance(v, str) or re.search(CONTROL_CHARS, v) or len(v) > 1000:
            raise ApiError(400, f"bad value for {k}")
        if remote_key(k):
            raise ApiError(400, f"{k} cannot be changed from the web page; the owner uses MCSrcon on the server")
    p = d / "server.properties"
    lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
    seen = set()
    for i, line in enumerate(lines):
        if line and not line.startswith("#") and "=" in line:
            k = line.split("=", 1)[0]
            if k in updates:
                lines[i] = f"{k}={updates[k]}"
                seen.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in seen]
    mf.write_atomic(p, "\n".join(lines) + "\n")


# --------------------------------------------------------------------------
# Creating servers, EULA
# --------------------------------------------------------------------------
def stamp(text: str) -> str:
    """Give line 2 of a Minecraft file today's date, as Minecraft writes it (same as MCS.lib)."""
    now = time.strftime("%a %b %d %H:%M:%S %Z %Y")
    return re.sub(r"\A(.*\n)#.*", lambda m: f"{m.group(1)}#{now}", text)


def eula_agreed() -> bool:
    """One yes for the whole install, kept by mcseula (#26). Existing servers never depend on it, only new ones."""
    return eula.agreed()


def eula_changed() -> None:
    """Runs once when the daily check finds new EULA text. Players hear about it only when the operator turned
    eula_say on in Settings: a `say` reaches everyone on the server, not just ops."""
    if not web_settings()["eula_say"]:
        return
    for name in instance_names():
        with contextlib.suppress(ApiError, OSError, mf.McsError):
            if not mf.is_proxy(mf.load_meta(INSTANCES / name)):  # Velocity has no "say", and its players are on the servers
                send_console(name, "say The Minecraft EULA has changed. This server is not affected and keeps running.")


def create_instance(name: str, agree: bool, port: int | None = None, op_name: str = "", seed: str = "",
                    kind: str = "game") -> str:
    """Returns a warning for the person, or "" (a proxy on a port a game server already uses)."""
    if not mf.NAME_RE.match(name or ""):
        raise ApiError(400, "names may only use letters, numbers, dot, underscore and dash")
    if kind == "proxy":  # Velocity: no EULA, world, whitelist or server.properties. Its jar comes next, on the Mods tab.
        return mf.make_proxy(name, port if port is not None else mf.PROXY_PORT)[1]
    if len(seed) > 128 or re.search(r"[\x00-\x1f\x7f]", seed):
        raise ApiError(400, "the world seed can be up to 128 characters, on one line")
    d = INSTANCES / name
    if d.exists():
        raise ApiError(409, f"{name} already exists")
    port = mf.check_port(port) if port is not None else mf.suggest_port()
    # The whitelist is on by default, so a server nobody is allowed on is useless:
    # insist on a first player, and check the name exists before creating anything.
    mf.lookup_player(op_name, True)
    if not eula_agreed():
        if not agree:
            raise ApiError(400, "you must accept the Minecraft EULA (https://aka.ms/MinecraftEULA) to run a server")
        eula.record_yes()  # the person just ticked "I accept": the only place the web page writes a yes
    INSTANCES.mkdir(parents=True, exist_ok=True)
    d.mkdir()
    os.chmod(d, 0o2770)
    eula = (LIB / "eula.txt").read_text(encoding="utf-8").replace("eula=false", "eula=true")
    mf.write_atomic(d / "eula.txt", stamp(eula))
    props = stamp((LIB / "server.properties").read_text(encoding="utf-8"))
    props = re.sub(r"^level-name=NULL", f"level-name={name}", props, flags=re.M)
    props = re.sub(r"^motd=.*", f"motd=Welcome to {name}", props, flags=re.M)
    mf.write_atomic(d / "server.properties", props)
    mf.ensure_conf(d)
    for f in ("eula.txt", "server.properties", "service.conf"):
        os.chmod(d / f, 0o660)
    save_properties(d, {"server-port": str(port), **({"level-seed": seed} if seed else {})})
    try:
        mf.add_player(d, op_name, op=True)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return ""


# --------------------------------------------------------------------------
# Background jobs (one at a time; output is captured from mcsfetch)
# --------------------------------------------------------------------------
class Job:
    def __init__(self, title: str):
        self.id = secrets.token_hex(6)
        self.title, self.state, self.rc = title, "running", None
        self.lines: list[str] = []
        self.started = time.time()
        self._partial = ""

    def write(self, s: str) -> int:
        self._partial += s
        *done, self._partial = self._partial.split("\n")
        self.lines.extend(x for x in done if x != "")
        return len(s)

    def flush(self) -> None:
        pass

    def add(self, line: str) -> None:
        self.lines.append(line)

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "state": self.state, "rc": self.rc,
                "lines": self.lines + ([self._partial] if self._partial else [])}


JOBS: dict[str, Job] = {}
JOB_LOCK = threading.Lock()


def start_job(title: str, fn) -> Job:
    if not JOB_LOCK.acquire(blocking=False):
        raise ApiError(409, "another task is still running, wait for it to finish")
    job = Job(title)
    JOBS[job.id] = job
    for old in sorted(JOBS.values(), key=lambda j: j.started)[:-15]:
        JOBS.pop(old.id, None)

    def target():
        try:
            with contextlib.redirect_stdout(job), contextlib.redirect_stderr(job):
                job.rc = fn(job)
            job.state = "done" if not job.rc else "failed"
        except Exception as e:  # noqa: BLE001 - report anything to the user
            job.add(f"error: {e}")
            job.rc, job.state = 1, "failed"
        finally:
            JOB_LOCK.release()

    threading.Thread(target=target, daemon=True).start()
    return job


def cli_job(title: str, argv: list[str]) -> Job:
    def fn(job):
        try:
            return mf.main(argv)
        except SystemExit as e:
            return int(e.code or 0) if isinstance(e.code, int) else 2
    return start_job(title, fn)


def backup_job(name: str, mode: str):
    """Run a backup through the shared code in mcsbackup (same checks as the timer)."""
    def fn(job: Job) -> int:
        try:
            with contextlib.redirect_stdout(job):
                if mode == "clean":
                    mb.backup_clean(name, only_if_changed=False)
                else:
                    mb.backup_live(name)
            return 0
        except mb.BackupError as e:
            job.add(f"backup failed: {e}")
            return 1
    return start_job(("Safe backup " if mode == "clean" else "Quick backup ") + name, fn)


def test_job(name: str, fname: str):
    def fn(job: Job) -> int:
        try:
            with contextlib.redirect_stdout(job):
                res = mb.test_backup(name, fname)
            return 1 if res["ok"] is False else 0
        except mb.BackupError as e:
            job.add(f"test failed: {e}")
            return 1
    return start_job(f"Test backup {fname}", fn)


def restore_job(name: str, fname: str):
    def fn(job: Job) -> int:
        try:
            with contextlib.redirect_stdout(job):
                res = mb.restore(name, fname)
            job.add(f"If that was a mistake, restore {res['undo']} to go back.")
            return 0
        except mb.BackupError as e:
            job.add(f"restore failed: {e}")
            return 1
    return start_job(f"Restore {name} from {fname}", fn)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
def list_files(name: str) -> dict:
    d = inst(name)
    meta = mf.load_meta(d)
    managed = {m["file"] for m in meta.get("mods", {}).values()}

    def listing(sub: str, exts: set[str] | None = None) -> list[dict]:
        base = d / sub if sub else d
        if not base.is_dir():
            return []
        out = []
        for p in sorted(base.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file() and not p.name.startswith(".") and (not exts or p.suffix.lower() in exts):
                out.append({"name": p.name, "size": p.stat().st_size, "managed": p.name in managed and sub in ("mods", "plugins")})
        return out
    root = [f for f in listing("", {".jar", ".toml"}) if f["name"].endswith(".jar") or
            (mf.is_proxy(meta) and f["name"] == mf.VELOCITY_TOML)]
    return {"root": root, "mods": listing("mods"), "plugins": listing("plugins"), "config": listing("config")}


def safe_upload_name(name: str, exts: set[str]) -> str:
    name = os.path.basename(name or "")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._+()\[\]' -]{0,150}", name) or Path(name).suffix.lower() not in exts:
        raise ApiError(400, f"file name/type not allowed (allowed: {', '.join(sorted(exts))})")
    return name


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
ROUTES: list[tuple[str, re.Pattern, object]] = []


def route(method: str, pattern: str, auth: bool = True):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn, auth))
        return fn
    return deco


_VERSION_CACHE: dict[tuple[str, bool], tuple[float, list]] = {}


@route("POST", "/api/login", auth=False)
def api_login(h, m, q, body):
    ip = h.client_address[0]
    now = time.time()
    recent = [t for t in FAILS.get(ip, []) if now - t < FAIL_WINDOW]
    FAILS[ip] = recent
    if len(recent) >= MAX_FAILS:
        raise ApiError(429, "too many wrong keys from this address; wait ten minutes and try again")
    time.sleep(0.5)
    given = str((body or {}).get("key", "")).strip()
    k = find_key(given) if given else None
    if not k:
        recent.append(now)
        log(f"failed login from {ip}")
        audit("-", ip, "login failed")
        time.sleep(1)
        raise ApiError(401, "that key is not right")
    FAILS.pop(ip, None)
    sid = secrets.token_urlsafe(32)
    SESSIONS[sid] = (time.time() + SESSION_SECONDS, k["id"])
    audit(k["label"], ip, "login")
    h.set_cookie = f"mcs_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}"
    return {"ok": True}


@route("POST", "/api/logout")
def api_logout(h, m, q, body):
    SESSIONS.pop(h.session_id or "", None)
    h.set_cookie = "mcs_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
    return {"ok": True}


@route("GET", "/api/auth", auth=False)
def api_auth(h, m, q, body):
    return {"authed": h.authed, "who": h.key_label if h.authed else None}


@route("GET", "/api/instances")
def api_instances(h, m, q, body):
    names = instance_names()
    states = unit_states(names)
    return [describe(n, states.get(n, {})) for n in names]


@route("POST", "/api/instances")
def api_create(h, m, q, body):
    port = body.get("port")
    if port in (None, ""):
        port = None
    elif isinstance(port, bool) or not str(port).isdigit():
        raise ApiError(400, "the game port must be a number")
    note = create_instance(str(body.get("name", "")), bool(body.get("agree")), int(port) if port is not None else None,
                           str(body.get("op_name", "")).strip(), str(body.get("seed", "")).strip(),
                           "proxy" if body.get("kind") == "proxy" else "game")
    return {"ok": True, "warning": note}


@route("GET", "/api/newserver")
def api_newserver(h, m, q, body):
    # door: what a new proxy would say about its default port (who already uses 25565), if anything
    return {"agreed": eula_agreed(), "url": eula.URL, "port": mf.suggest_port(), "proxy_port": mf.PROXY_PORT,
            "door": mf.door_note(mf.PROXY_PORT)}


def online_mode(d: Path) -> bool:
    """Players are known by their real accounts: online-mode on, or behind a forwarding proxy (#108)."""
    return mf.real_accounts(d)


def skin_data(uuid: str) -> dict:
    """A player's skin for the page, as a data: address so the page never loads a picture from outside
    (the page's CSP stays 'self'). {"skin": None} when skins are off, the player uses a default skin,
    or Mojang could not be reached: the name and UUID are what count, the picture is a help."""
    if not web_settings()["player_skins"]:
        return {"skin": None, "slim": False, "off": True}
    try:
        r = mf.player_skin(uuid)
    except mf.McsError:
        return {"skin": None, "slim": False}
    skin = "data:image/png;base64," + base64.b64encode(r["png"]).decode() if r["png"] else None
    return {"skin": skin, "slim": r["slim"]}


@route("GET", r"/api/instances/([^/]+)/players")
def api_player_list(h, m, q, body):
    """The whitelist and operators, for the players panel. No skins here: the page asks for each one after."""
    name = m.group(1)
    d = inst(name)
    # How many are on now: asked the way the game's server list asks (the backup tool's check). None when the server
    # is stopped or does not answer (enable-status=false), so the page shows no number rather than a wrong one.
    online = mb.players_online(name) if describe(name)["state"] == "active" else None
    return {"players": mf.list_players(d), "online_mode": online_mode(d),
            "whitelist": mf.read_prop(d, "white-list", "false").lower() == "true",
            "online": online, "max": mf.read_prop(d, "max-players", "")}


@route("GET", r"/api/instances/([^/]+)/players/lookup")
def api_player_lookup(h, m, q, body):
    """Look a player up BEFORE adding them (#54): by name or UUID, and show who it is. Nothing is saved here."""
    d = inst(m.group(1))
    online = online_mode(d)
    uuid, exact = mf.find_player(q.get("q", [""])[0], online)
    row = next((r for r in mf.list_players(d) if r["uuid"] == uuid), None)
    out = {"uuid": uuid, "name": exact, "online_mode": online,
           "listed": bool(row and row["listed"]), "op": bool(row and row["op"])}
    out.update(skin_data(uuid) if online else {"skin": None, "slim": False})
    return out


@route("GET", r"/api/skins/([0-9a-fA-F-]{32,36})")
def api_skin(h, m, q, body):
    """One player's skin, for the faces in the whitelist."""
    if not mf.UUID_RE.match(m.group(1)):
        raise ApiError(400, "bad UUID")
    return skin_data(m.group(1))


@route("POST", r"/api/instances/([^/]+)/players")
def api_players(h, m, q, body):
    name, pname, op = m.group(1), str(body.get("name", "")).strip(), bool(body.get("op"))
    expect = str(body.get("uuid") or "").strip() or None  # the UUID the page showed before Add was pressed
    if expect and not mf.UUID_RE.match(expect):
        raise ApiError(400, "bad UUID")
    d = inst(name)  # 404 for a server that does not exist
    if mf.is_proxy(mf.load_meta(d)):
        raise ApiError(400, "a Velocity proxy has no whitelist of its own: add players on the game servers behind it")
    if describe(name)["state"] == "active":
        # A running server rewrites whitelist.json and ops.json itself (a file edit made now can be lost when it
        # stops), so ask the server to do it through its own console.
        if not mf.PLAYER_RE.match(pname):
            raise ApiError(400, "a Minecraft name is 3-16 letters, numbers or underscores")
        if expect:  # the server looks the name up itself; make sure it is still the player that was shown
            uuid, pname = mf.lookup_player(pname, online_mode(d))
            mf.check_expected(uuid, expect)
            if not mf.PLAYER_RE.match(pname):  # Mojang's spelling goes into a console command: plain names only
                raise ApiError(400, "Mojang sent back a name that is not a plain Minecraft name")
        send_console(name, f"whitelist add {pname}")
        if op:
            send_console(name, f"op {pname}")
        return {"name": pname, "live": True}
    r = mf.add_player(d, pname, op=op, expect=expect)
    r["note"] = "A running server needs 'whitelist reload' (or a restart) to pick this up."
    return r


@route("POST", r"/api/instances/([^/]+)/players/remove")
def api_player_remove(h, m, q, body):
    """Take a player off the whitelist and the operator list."""
    name, uuid = m.group(1), str(body.get("uuid", "")).strip().lower()
    if not mf.UUID_RE.match(uuid) or "-" not in uuid:
        raise ApiError(400, "bad UUID")
    d = inst(name)
    if describe(name)["state"] == "active":
        row = next((r for r in mf.list_players(d) if r["uuid"] == uuid), None)
        if not row:
            raise ApiError(404, "that player is not on the whitelist or the operator list")
        if not mf.PLAYER_RE.match(row["name"]):  # the name goes into a console command: only a plain name
            raise ApiError(409, "that entry has an odd name; stop the server and remove it here")
        send_console(name, f"whitelist remove {row['name']}")
        if row["op"]:
            send_console(name, f"deop {row['name']}")
        return {"name": row["name"], "live": True}
    return mf.remove_player(d, uuid)


@route("GET", "/api/eula")
def api_eula(h, m, q, body):
    return {"agreed": eula_agreed(), "url": eula.URL}


@route("GET", r"/api/instances/([^/]+)")
def api_instance(h, m, q, body):
    name = m.group(1)
    d = inst(name)
    info = describe(name)
    meta = mf.load_meta(d)
    files = list_files(name)
    # Jars put in by hand that the last update check could not match to a site, with the reason. Only the ones
    # still in the folder: a file deleted since then is no longer worth a line.
    here = {f["name"] for f in files["plugins" if meta.get("type") in mf.PLUGIN_TYPES else "mods"]}
    info.update(conf=read_conf(d), jars=[f["name"] for f in files["root"] if f["name"].endswith(".jar")], jdks=list_jdks(),
                properties=read_props(d), mods=meta.get("mods", {}),
                untracked={k: v for k, v in meta.get("untracked", {}).items() if k in here},
                # tracked mods whose jar is no longer in the folder: shown as missing, never as a second copy
                mods_missing=sorted(k for k, v in meta.get("mods", {}).items() if v.get("file") not in here
                                    and str(v.get("file")) + mf.DISABLED not in here),
                needs_from=sorted(mf.NEEDS))  # the sites that can say what a mod needs (#22)
    # The server jar's hash check counts only while the jar in use is the one Magrathea downloaded and checked.
    same_jar = info["jar"] == meta.get("jar")
    info.update(jar_checked=meta.get("jar_checked", "") if same_jar else "",
                jar_changed=same_jar and bool(meta.get("jar_changed")))
    for u in info["untracked"].values():  # the links come from inside a jar: checked again before the page gets them
        if isinstance(u, dict):
            u["links"] = modcheck.web_links(u.get("links") if isinstance(u.get("links"), dict) else {})
    if info["proxy"]:  # its settings page reads velocity.toml instead (none until the jar is downloaded)
        try:
            info.update(velocity=velo.read(d), velocity_chain=velo.chain(d, name))
        except (mf.McsError, OSError, UnicodeDecodeError):
            info.update(velocity=[], velocity_chain={"via": None, "geyser": None, "floodgate": False, "key": False,
                                                     "servers": [], "try": [], "notes": []})
    recorded = bool(info["type"] and info["mc"])  # if not, offer what the files suggest; the world's version is always useful
    info["detected"] = {"world_mc": mf.world_version(d)} if recorded else mf.detect(d, info["jar"])
    # online-mode=false where nothing else checks logins (#50): the next start turns it back on, unless allowed
    sp = d / "server.properties"
    if not info["proxy"] and sp.is_file():
        why = mr.open_offline(mr.values(sp.read_text(encoding="utf-8", errors="replace")), d)
        info["offline"] = {"why": why, "allowed": mr.OFFLINE in mr.load().get(name, [])} if why else None
    return info


def tick_command(meta: dict) -> str | None:
    """The command that reports the tick rate, as the page's console chips use: Paper's own "tps"; vanilla and Fabric
    have "tick query" from Minecraft 1.20.3 on (year versions such as 26.1 count), and nothing before."""
    if meta.get("type") == "paper":
        return "tps"
    nums = [int(x) if x.isdigit() else 0 for x in str(meta.get("mc", "")).split(".")[:3]] + [0, 0, 0]
    return "tick query" if meta.get("type") and tuple(nums[:3]) >= (1, 20, 3) else None


TICK_MSPT = re.compile(r"Average time per tick:\s*([0-9]+(?:\.[0-9]+)?)\s*ms")
TICK_TARGET = re.compile(r"Target tick rate:\s*([0-9]+(?:\.[0-9]+)?)")
TICK_TPS = re.compile(r"TPS from last 1m, 5m, 15m:\s*\*?([0-9]+(?:\.[0-9]+)?)")


def tick_answer(lines: list[str]) -> str | None:
    """Gives: a short answer for the card's button from the server's reply, or None if the reply isn't in yet.
    Reply wording from memory, not checked against every version: vanilla's tick query prints "Target tick rate: 20.0
    per second" and "Average time per tick: 3.2ms (Target: 50.0ms)"; Paper's tps prints "TPS from last 1m, 5m, 15m: 20.0, ..."."""
    text = "\n".join(lines)
    if m := TICK_TPS.search(text):
        return f"{float(m.group(1)):.1f} TPS"
    if m := TICK_MSPT.search(text):
        mspt = float(m.group(1))
        t = TICK_TARGET.search(text)
        target = float(t.group(1)) if t else 20.0
        tps = target if mspt <= 0 else min(target, 1000 / mspt)
        return f"{tps:.1f} TPS · {mspt:.1f} ms"
    return None


@route("POST", r"/api/instances/([^/]+)/tick")
def api_tick(h, m, q, body):
    """Ask a running server for its tick rate, once (#64): send the command, then read this run's replies from the
    journal for a few seconds. On request only, never on a timer, so the console and log aren't filled with it."""
    name = m.group(1)
    d = inst(name)
    cmd, r = tick_command(mf.load_meta(d)), runs(d)
    if not cmd:
        raise ApiError(400, "this server's version has no tick rate command (Minecraft 1.20.3 or newer, or Paper)")
    if not r:
        raise ApiError(409, "the server is not running, or was started before this version of Magrathea")
    since = int(time.time()) - 1
    send_console(name, cmd)
    for _ in range(8):
        time.sleep(0.5)
        out = subprocess.run(["journalctl", "--no-pager", f"--since=@{since}"] + journal_args(name, r[-1][0]),
                             capture_output=True, timeout=10)
        answer = tick_answer([t for raw in out.stdout.splitlines() if (t := journal_text(raw, name)) is not None])
        if answer:
            return {"text": answer}
    raise ApiError(504, "the server did not answer in 4 seconds")


@route("GET", r"/api/instances/([^/]+)/lastrun")
def api_last_run(h, m, q, body):
    inst(m.group(1))
    return last_run(m.group(1))


@route("GET", r"/api/instances/([^/]+)/icon")
def api_icon(h, m, q, body):
    """The server's icon (#63), checked by read_icon. 404 means the page keeps its plain tile."""
    icon = read_icon(inst(m.group(1)))
    if not icon:
        raise ApiError(404, "no icon")
    h._send(200, icon[0], "image/png", {"Cache-Control": "private, max-age=3600"})  # the page adds ?v=<change time>


@route("POST", r"/api/instances/([^/]+)/action")
def api_action(h, m, q, body):
    unit_action(m.group(1), str(body.get("action", "")))
    return {"ok": True}


@route("POST", r"/api/instances/([^/]+)/command")
def api_command(h, m, q, body):
    inst(m.group(1))
    send_console(m.group(1), str(body.get("command", "")))
    return {"ok": True}


@route("PUT", r"/api/instances/([^/]+)/service")
def api_service(h, m, q, body):
    d = inst(m.group(1))
    values = validate_service(values_object(body))
    if "SERVER" in values and not (d / values["SERVER"]).is_file():
        raise ApiError(400, f"{values['SERVER']} is not in the server folder")
    conf = mf.ensure_conf(d)
    for k, v in values.items():
        mf.set_conf(conf, k, v)
    return {"ok": True}


@route("PUT", r"/api/instances/([^/]+)/properties")
def api_properties(h, m, q, body):
    values = values_object(body)
    d = inst(m.group(1))
    if mf.is_proxy(mf.load_meta(d)):
        raise ApiError(400, "a Velocity proxy has no server.properties: its settings are in velocity.toml")
    if "server-port" in values:
        v = str(values["server-port"])
        if not v.isdigit():
            raise ApiError(400, "server-port must be a number")
        mf.check_port(int(v), skip=m.group(1))
    save_properties(d, values)
    return {"ok": True, "warnings": [mf.online_mode_warning()] if str(values.get("online-mode", "")).lower() == "false" else []}


@route("PUT", r"/api/instances/([^/]+)/velocity")
def api_velocity(h, m, q, body):
    """A Velocity proxy's settings: only the ones mcsvelocity lists, each changed on its own line of velocity.toml."""
    values = values_object(body)
    d = inst(m.group(1))
    if not mf.is_proxy(mf.load_meta(d)):
        raise ApiError(400, "only a Velocity proxy has velocity.toml settings")
    velo.write(d, values, skip=m.group(1))
    return {"ok": True, "warnings": [VELOCITY_OFFLINE] if values.get("online-mode") == "false" else []}


@route("POST", r"/api/instances/([^/]+)/floodgate-key")
def api_floodgate_key(h, m, q, body):
    """Copy the proxy's Floodgate key to one server behind it on this computer (Bedrock players need the same key on
    both). Only a server velocity.toml lists, matched by its port; the key itself never comes back to the page."""
    d = inst(m.group(1))
    server = str(body.get("server", ""))
    if not mf.NAME_RE.fullmatch(server):
        raise ApiError(400, "bad server name")
    inst(server)
    if not mf.is_proxy(mf.load_meta(d)):
        raise ApiError(400, "only a Velocity proxy shares its Floodgate key")
    where = velo.copy_floodgate_key(d, m.group(1), server)
    return {"ok": True, "where": where}


VELOCITY_OFFLINE = ("online-mode is off on the proxy: it no longer checks players against Mojang, so anyone can join "
                    "as any name, and the servers behind it believe the proxy. Use it only on purpose.")


@route("GET", r"/api/instances/([^/]+)/files")
def api_files(h, m, q, body):
    return list_files(m.group(1))


@route("DELETE", r"/api/instances/([^/]+)/files")
def api_delete_file(h, m, q, body):
    d = inst(m.group(1))
    where = q.get("dir", [""])[0]
    if where not in UPLOAD_DIRS or where == "root":
        raise ApiError(400, "can only delete from mods, plugins or config")
    name = safe_upload_name(q.get("name", [""])[0], UPLOAD_DIRS[where][1])
    target = d / UPLOAD_DIRS[where][0] / name
    if not target.is_file():
        raise ApiError(404, "no such file")
    target.unlink()
    meta = mf.load_meta(d)
    for k in [k for k, v in meta.get("mods", {}).items() if v["file"] == name]:
        meta["mods"].pop(k)
    if meta:
        mf.save_meta(d, meta)
    return {"ok": True}


@route("PUT", r"/api/instances/([^/]+)/upload")
def api_upload(h, m, q, body):
    d = inst(m.group(1))
    where = q.get("dir", [""])[0]
    if where not in UPLOAD_DIRS:
        raise ApiError(400, "dir must be root, mods, plugins or config")
    sub, exts = UPLOAD_DIRS[where]
    proxy_toml = where == "root" and q.get("name", [""])[0] == mf.VELOCITY_TOML and mf.is_proxy(mf.load_meta(d))
    # A proxy's settings file is the one extra thing its main folder takes (no settings page for it yet).
    name = mf.VELOCITY_TOML if proxy_toml else safe_upload_name(q.get("name", [""])[0], exts)
    limits = f"upload must be 1 byte to {MAX_UPLOAD >> 20} MiB"
    length = content_length(h.headers, MAX_UPLOAD, limits)
    if length == 0 or (proxy_toml and length > 1 << 20):
        raise ApiError(400, "velocity.toml must be 1 byte to 1 MiB" if proxy_toml else limits)
    dest = d / sub if sub else d
    if not dest.is_dir():
        dest.mkdir(parents=True)
        os.chmod(dest, 0o2770)
    fd, tmp = tempfile.mkstemp(prefix=".mcs-", suffix=".part", dir=dest)
    try:
        with os.fdopen(fd, "wb") as out:
            left, first = length, True
            while left > 0:
                try:
                    chunk = h.rfile.read(min(1 << 20, left))
                except TimeoutError:
                    raise ApiError(408, "upload stalled") from None
                if not chunk:
                    raise ApiError(400, "upload ended early")
                if first and name.endswith(".jar") and not chunk.startswith(b"PK\x03\x04"):
                    raise ApiError(400, "that does not look like a jar file")
                first = False
                out.write(chunk)
                left -= len(chunk)
        os.chmod(tmp, 0o660)
        os.replace(tmp, dest / name)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    return {"ok": True, "name": name, "size": length}


@route("GET", r"/api/versions")
def api_versions(h, m, q, body):
    kind = q.get("type", ["vanilla"])[0]
    if kind not in mf.JAR_TYPES:
        raise ApiError(400, "unknown server type")
    experimental = q.get("experimental", [""])[0] == "1"  # snapshots and pre-releases too (#27)
    ts, cached = _VERSION_CACHE.get((kind, experimental), (0, []))
    if time.time() - ts > 600:
        try:
            cached = mf.list_versions(kind, experimental)
        except mf.McsError as e:
            raise ApiError(502, str(e)) from None
        _VERSION_CACHE[(kind, experimental)] = (time.time(), cached)
    return cached[:60]


@route("POST", r"/api/instances/([^/]+)/jar")
def api_jar(h, m, q, body):
    name = m.group(1)
    inst(name)
    kind, mc = str(body.get("type", "")), str(body.get("mc", "latest"))
    if kind not in mf.JAR_TYPES or not re.fullmatch(r"latest|[0-9][A-Za-z0-9._-]{0,30}", mc):
        raise ApiError(400, "bad server type or version")
    _NEWER_CACHE.pop(name, None)  # the next look at the jar tab checks again
    argv = ["jar", name, "--type", kind, "--mc", mc] + (["--experimental"] if body.get("experimental") is True else [])
    return cli_job(f"Download {kind} {mc} for {name}", argv).to_dict()


# Is a newer jar out? (#27) Asked when the jar tab is drawn, at most every 6 hours per server: it reads the same
# public version lists as the download picker, nothing about the server is sent.
_NEWER_CACHE: dict[str, tuple[float, str, dict]] = {}


@route("GET", r"/api/instances/([^/]+)/newer")
def api_newer(h, m, q, body):
    name = m.group(1)
    meta = mf.load_meta(inst(name))
    key = f"{meta.get('type')} {meta.get('mc')} {mf.current_build(meta)}"
    ts, was, cached = _NEWER_CACHE.get(name, (0, "", {}))
    if was != key or time.time() - ts > 6 * 3600:
        try:
            cached = mf.jar_news(meta)
        except mf.McsError as e:
            raise ApiError(502, str(e)) from None
        except (KeyError, TypeError, ValueError, AttributeError):  # a version list in a shape we don't know
            raise ApiError(502, "could not read the version list") from None
        _NEWER_CACHE[name] = (time.time(), key, cached)
    return cached


@route("POST", r"/api/instances/([^/]+)/record")
def api_record(h, m, q, body):
    name = m.group(1)
    inst(name)
    kind, mc = str(body.get("type", "")), str(body.get("mc", ""))
    if kind not in mf.JAR_TYPES or not mf.MC_VERSION_RE.fullmatch(mc):
        raise ApiError(400, "bad server type or version")
    return cli_job(f"Record {name} as {kind} {mc}", ["record", name, "--type", kind, "--mc", mc]).to_dict()


@route("GET", r"/api/instances/([^/]+)/search")
def api_search(h, m, q, body):
    d = inst(m.group(1))
    meta = mf.load_meta(d)
    query = q.get("q", [""])[0].strip()
    source = q.get("source", ["modrinth"])[0]
    if not query or len(query) > 100 or source not in ("modrinth", "curseforge", "both"):
        raise ApiError(400, "need a search term (and a valid source)")
    if not meta.get("mc") or not meta.get("loader"):
        raise ApiError(400, "download a server jar first so the version and loader are known")
    try:
        return mf.search_rows(query, meta["mc"], meta["loader"], source, 12)
    except mf.McsError as e:
        raise ApiError(502, str(e)) from None


@route("POST", r"/api/instances/([^/]+)/mods")
def api_add_mods(h, m, q, body):
    name = m.group(1)
    inst(name)
    specs = body.get("specs", [])
    if not specs or not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9:_.-]{1,80}", s) for s in specs):
        raise ApiError(400, "bad mod list")
    argv = ["add", name, *specs, "--source", "curseforge" if body.get("source") == "curseforge" else "modrinth"]
    if body.get("allow_beta"):
        argv.append("--allow-beta")
    return cli_job(f"Install {', '.join(specs)}", argv).to_dict()


@route("POST", r"/api/instances/([^/]+)/mods/remove")
def api_remove_mod(h, m, q, body):
    name = m.group(1)
    inst(name)
    key = str(body.get("key", ""))
    if not re.fullmatch(r"[A-Za-z0-9:_.-]{1,80}", key):
        raise ApiError(400, "bad mod key")
    argv = ["remove", name, key] + (["--prune"] if body.get("prune", True) else [])
    return cli_job(f"Remove {key}", argv).to_dict()


@route("POST", r"/api/instances/([^/]+)/mods/keep")
def api_keep_mod(h, m, q, body):
    """Leave a mod the operator changed out of updates, or put it back. Only mcs.json changes."""
    name = m.group(1)
    inst(name)
    key = str(body.get("key", ""))
    if not re.fullmatch(r"[A-Za-z0-9:_.-]{1,80}", key):
        raise ApiError(400, "bad mod key")
    keep = body.get("keep") is True
    argv = ["keep", name, key] + ([] if keep else ["--off"])
    return cli_job(("Keep " if keep else "Update again: ") + key, argv).to_dict()


@route("POST", r"/api/instances/([^/]+)/mods/needs")
def api_mod_needs(h, m, q, body):
    """Install what one jar needs, as the site it came from lists it (#22). Takes a bare jar file name only:
    MCSfetch looks it up in mcs.json, never opens a path built from it."""
    name = m.group(1)
    inst(name)
    file = str(body.get("file", ""))
    try:
        ok = mf.safe_name(file) == file
    except mf.McsError:
        ok = False
    if not ok:
        raise ApiError(400, "bad file name")
    argv = ["needs", name, file] + (["--allow-beta"] if body.get("allow_beta") else [])
    return cli_job(f"Install what {file} needs", argv).to_dict()


@route("POST", r"/api/instances/([^/]+)/mods/update")
def api_update_mods(h, m, q, body):
    name = m.group(1)
    inst(name)
    apply_ = bool(body.get("apply"))
    argv = ["update", name] + (["--apply"] if apply_ else [])
    if body.get("allow_beta"):
        argv.append("--allow-beta")
    return cli_job(("Update mods" if apply_ else "Check for mod updates"), argv).to_dict()


@route("GET", r"/api/jobs/([0-9a-f]+)")
def api_job(h, m, q, body):
    job = JOBS.get(m.group(1))
    if not job:
        raise ApiError(404, "no such task")
    return job.to_dict()


@route("GET", r"/api/instances/([^/]+)/backups")
def api_backups(h, m, q, body):
    name = m.group(1)
    inst(name)
    return mb.list_backups(name)


@route("POST", r"/api/instances/([^/]+)/backups")
def api_backup_create(h, m, q, body):
    name = m.group(1)
    inst(name)
    mode = str((body or {}).get("mode", "live"))
    if mode not in ("live", "clean"):
        raise ApiError(400, "mode must be clean (safe: restarts the server) or live")
    return backup_job(name, mode).to_dict()


def backup_file(name: str, fname: str) -> Path:
    """The backup a request names. The name arrives as it was in the address, so a "+" in a time zone (#19) comes
    as %2B: decode it first. The decoded name must still be exactly a backup name of this server (backup_path)."""
    inst(name)
    try:
        return mb.backup_path(name, urllib.parse.unquote(fname, errors="strict"))
    except UnicodeDecodeError:
        raise ApiError(400, "bad backup name") from None
    except mb.BackupError as e:
        raise ApiError(404 if "no such" in str(e) else 400, str(e)) from None


@route("DELETE", r"/api/instances/([^/]+)/backups/([^/]+)")
def api_backup_delete(h, m, q, body):
    backup_file(m.group(1), m.group(2)).unlink()
    return {"ok": True}


@route("POST", r"/api/instances/([^/]+)/backups/([^/]+)/restore")
def api_backup_restore(h, m, q, body):
    name = m.group(1)
    fname = backup_file(name, m.group(2)).name
    if (body or {}).get("confirm") is not True:
        raise ApiError(400, "restoring replaces the server's files; send confirm: true")
    return restore_job(name, fname).to_dict()


@route("POST", r"/api/instances/([^/]+)/backups/([^/]+)/test")
def api_backup_test(h, m, q, body):
    name = m.group(1)
    fname = backup_file(name, m.group(2)).name
    return test_job(name, fname).to_dict()


@route("GET", "/api/deleted")
def api_deleted(h, m, q, body):
    """What deleted servers left in backups/deleted (#77), for the home page's card. Only folders that fit MCSdelete's
    name pattern and aren't links (md.deleted_folders); the archive's own name is not sent."""
    out = []
    for p in md.deleted_folders():
        i = md.deleted_info(p)
        out.append({"folder": i["folder"], "name": i["name"], "deleted": i["deleted"], "size": i["size"],
                    "exists": i["exists"], "restorable": i["archive"] is not None})
    return out


@route("POST", r"/api/deleted/([^/]+)/restore")
def api_deleted_restore(h, m, q, body):
    folder = m.group(1)
    if not md.DELETED_RE.fullmatch(folder):
        raise ApiError(400, "not a deleted server's folder")
    if (body or {}).get("confirm") is not True:
        raise ApiError(400, "send confirm: true")

    def fn(job: Job) -> int:
        try:
            md.restore_deleted(folder)
            return 0
        except (md.Refused, mb.BackupError) as e:
            job.add(f"Nothing was restored: {e}")
            return 1
    return start_job(f"Restore the deleted server from {folder}", fn).to_dict()


@route("GET", "/api/offbox")
def api_offbox(h, m, q, body):
    return mb.offbox_status()


def mod_problems(name: str) -> list[dict]:
    d = inst(name)
    meta = mf.load_meta(d)
    return modcheck.check(d, str(meta.get("mc", "")), read_conf(d).get("JAVA_HOME", ""), str(meta.get("loader", "")))


@route("GET", r"/api/instances/([^/]+)/modcheck")
def api_modcheck(h, m, q, body):
    return mod_problems(m.group(1))


def machine_servers(states: dict[str, dict] | None = None) -> list[dict]:
    """Each server's memory setting, whether it runs or starts at boot, and what it uses now: for the memory notice."""
    names = instance_names()
    states = unit_states(names) if states is None else states
    out = []
    for n in names:
        st = states.get(n, {})
        mem = st.get("MemoryCurrent", "")
        out.append({"running": st.get("ActiveState") in ("active", "activating", "reloading"),
                    "enabled": st.get("UnitFileState", "") == "enabled",
                    "xmx": machine.xmx_bytes(read_conf(INSTANCES / n).get("RAM", "")),
                    "memory": int(mem) if mem.isdigit() else None})
    return out


@route("GET", "/api/machine")
def api_machine(h, m, q, body):
    """The machine at a glance (#18): memory, swap, load, disk, and how much room each server's folder takes.
    Read-only; nothing in the request picks a path."""
    names = instance_names()
    return {**machine.snapshot(HOME), "sizes": machine.sizes({n: INSTANCES / n for n in names})}


def crash_notices(states: dict[str, dict]) -> list[dict]:
    """A server that crashed and was restarted by systemd (Restart=on-failure), while it runs again (#101).
    systemd counts those restarts (NRestarts) and starts the count again when someone starts the server by hand;
    restarts_of also reads the run before's .mcs-ended line, for a systemd that leaves the count at 0.
    One notice per run, so hiding it hides only this crash; opening the last run hides it too (the page does that)."""
    out = []
    for name, st in states.items():
        restarts = restarts_of(INSTANCES / name, st)
        r = runs(INSTANCES / name)
        if not restarts or st.get("ActiveState") not in ("active", "activating") or len(r) < 2:
            continue
        at = datetime.datetime.fromtimestamp(r[-1][1]).astimezone().strftime("%H:%M %Z")
        times = "" if restarts == 1 else f" It has restarted itself {restarts} times since it was last started by hand."
        out.append({"id": f"crash:{name}:{r[-1][0][:8]}", "level": "warn", "server": name, "tab": "lastrun", "howto": None,
                    "text": f"{name} stopped unexpectedly and restarted itself at {at}.{times} The last run shows what happened."})
    return out


STUCK_AFTER = 120  # seconds; the page's own "still starting" note starts at 2 minutes too (maintainer, 2026-12-07)


def start_notices(states: dict[str, dict]) -> list[dict]:
    """A server that is taking long to start, or that systemd stopped because it did not finish starting in time
    (#96). Before this, a hang was only shown on that server's own page. A start that times out is not tried again
    on its own (MCS-ended cancels systemd's retry), so the second notice stays until the server is started again."""
    out = []
    for name, st in states.items():
        secs = starting_for(st)
        r = runs(INSTANCES / name)
        run_id = r[-1][0][:8] if r else ""
        if secs is not None and secs >= STUCK_AFTER:
            out.append({"id": f"stuck:{name}:{run_id}", "level": "warn", "server": name, "tab": "console", "howto": None,
                        "text": f"{name} has been starting for {secs // 60} minutes, which is longer than usual. "
                                "The console shows where it is. At 5 minutes it is stopped and not tried again."})
        elif st.get("ActiveState") == "failed" and st.get("Result") == "timeout":
            out.append({"id": f"timeout:{name}:{run_id}", "level": "bad", "server": name, "tab": "lastrun", "howto": None,
                        "text": f"{name} did not finish starting within 5 minutes, so it was stopped and will not be "
                                "tried again on its own. Two mods that clash can hang a server like this: the Mods tab "
                                "lists what the check finds, and the last run shows where it stopped."})
    return out


@route("GET", "/api/notices")
def api_notices(h, m, q, body):
    out = mb.notices_all()
    states = unit_states(instance_names())
    try:
        out += machine.notices(machine.snapshot(HOME), machine_servers(states))
    except Exception as e:  # noqa: BLE001 - a odd /proc must never break the notices
        log(f"machine notices: {type(e).__name__}: {e}")
    out += crash_notices(states)
    out += start_notices(states)
    remote = mr.load()
    for name in instance_names():
        if remote.get(name):
            what = " and ".join("RCON" if c == "rcon" else "the management server" for c in remote[name])
            out.append({"id": f"remote:{name}:{'+'.join(remote[name])}", "level": "bad", "server": name, "tab": "settings",
                        "text": f"{name}: remote control is allowed ({what}). It keeps working if a web key is revoked.",
                        "howto": None})
        try:
            # A mod carried twice is only a warning on the Mods tab, but it is what hangs a server, so it is listed here
            # too (#96), as a warning that can be hidden.
            problems = [p for p in mod_problems(name) if p["level"] == "bad" or p["kind"] == "bundled"]
        except Exception:  # noqa: BLE001 - a odd jar must never break the notices
            continue
        for p in problems[:3]:
            out.append({"id": f"mods:{name}:{p['kind']}:{p['file']}", "level": p["level"], "server": name, "tab": "mods",
                        "text": f"{name}: {p['text']} {p['fix']}".strip(), "howto": None})
        if len(problems) > 3:
            out.append({"id": f"mods:{name}:more", "level": "bad", "server": name, "tab": "mods",
                        "text": f"{name}: and {len(problems) - 3} more mod problems.", "howto": None})
    settings = web_settings()
    out += release.notices(settings["release_check"])
    out += eula.notices(settings["eula_check"], mf.mcspaths.VERSION, on_change=eula_changed)
    return out


@route("GET", r"/api/instances/([^/]+)/backup-schedule")
def api_backup_schedule(h, m, q, body):
    name = m.group(1)
    inst(name)
    return mb.status(name)


@route("PUT", r"/api/instances/([^/]+)/backup-schedule")
def api_backup_schedule_set(h, m, q, body):
    name = m.group(1)
    inst(name)
    try:
        mb.set_config(name, body or {})
    except mb.BackupError as e:
        raise ApiError(400, str(e)) from None
    return mb.status(name)


def web_settings() -> dict:
    """The web page's settings: the defaults, with whatever is saved in web.json on top. A broken file means defaults."""
    try:
        saved = json.loads(WEB_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {k: saved[k] if isinstance(saved.get(k), type(v)) else v for k, v in WEB_DEFAULTS.items()}


def server_zone() -> dict:
    """The server computer's time zone, so the page shows every time on the server's clock and names it (#19).
    name: the zone's name, such as America/Edmonton, when it can be found (the page then gets summer time right for
    any date); abbr and offset (minutes east of UTC): what it is right now, for when there is no name."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        try:
            name = os.readlink("/etc/localtime").split("zoneinfo/", 1)[1]
        except (OSError, IndexError):
            name = ""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}", name):
        name = ""
    now = time.localtime()
    return {"name": name, "abbr": time.strftime("%Z", now), "offset": (now.tm_gmtoff or 0) // 60}


@route("GET", r"/api/settings")
def api_settings(h, m, q, body):
    return {"curseforge_available": mf.curseforge_available(),
            "listen": h.server.server_address[0], "port": h.server.server_address[1],
            "version": release.installed_version() or "unknown", **web_settings(), "tz": server_zone()}


@route("PUT", r"/api/settings")
def api_settings_set(h, m, q, body):
    """Change web settings. Only known names, each with the same type as its default (a yes/no stays a yes/no)."""
    body = body or {}
    bad = [k for k in body if k not in WEB_DEFAULTS or type(body[k]) is not type(WEB_DEFAULTS[k])]
    if bad:
        raise ApiError(400, f"unknown or wrong type: {', '.join(sorted(map(str, bad)))[:200]}")
    new = {**web_settings(), **body}
    tmp = WEB_SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8")
    tmp.replace(WEB_SETTINGS)  # all or nothing: a crash mid-write cannot leave half a file
    return api_settings(h, m, q, None)


@route("GET", r"/api/help")
def api_help(h, m, q, body):
    """The text MCShelp prints, for the help box on the page (#35). Always the one file next to this program:
    nothing in the request can point it anywhere else."""
    try:
        return {"text": (LIB / "help.txt").read_text(encoding="utf-8")}
    except OSError:
        return {"text": ""}  # the page says it could not be read


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "MCSweb"
    sys_version = ""
    # Drop a connection that stops moving, so it cannot hold a thread for ever. Each wait for the other end
    # starts a new count, so a slow upload that keeps arriving is fine. Time MCS spends working is not counted.
    timeout = 60
    set_cookie: str | None = None
    session_id: str | None = None
    authed = False
    key_label = ""

    def log_message(self, fmt, *args):
        pass  # quiet; failed logins are logged explicitly

    # -- plumbing --
    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "")
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0].lstrip("[")
        return name.lower() in ALLOWED_HOSTS

    def _send(self, status: int, payload: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        if self.set_cookie:
            self.send_header("Set-Cookie", self.set_cookie)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json", {"Cache-Control": "no-store"})

    def _check_session(self) -> None:
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"(?:^|;\s*)mcs_session=([A-Za-z0-9_-]+)", cookie)
        sid = m.group(1) if m else None
        now = time.time()
        for k in [k for k, v in SESSIONS.items() if v[0] < now]:
            SESSIONS.pop(k, None)
        self.session_id = sid
        self.authed, self.key_label = False, ""
        if sid and sid in SESSIONS:
            key = key_by_id(SESSIONS[sid][1])  # a revoked key ends its sessions at once
            if key:
                self.authed, self.key_label = True, key["label"]
            else:
                SESSIONS.pop(sid, None)

    def _audit(self, path: str, status: int, body) -> None:
        detail = ""
        if isinstance(body, dict):
            if path.endswith("/command"):
                detail = str(body.get("command", ""))
            elif path.endswith("/action"):
                detail = str(body.get("action", ""))
        audit(self.key_label, self.client_address[0], f"{self.command} {path} -> {status}", detail)

    def _dispatch(self) -> None:
        if not self._host_ok():
            return self._json(400, {"error": "bad Host header"})
        self._check_session()
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path, urllib.parse.parse_qs(url.query)
        if not path.startswith("/api/"):
            return self._static(path)
        unsafe = self.command not in ("GET", "HEAD")
        if unsafe:
            origin = self.headers.get("Origin")
            if self.headers.get("X-MCS") != "1" or (origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host")):
                return self._json(403, {"error": "blocked (CSRF check)"})
        matched = False
        for method, pat, fn, auth in ROUTES:
            mt = pat.match(path)
            if not mt:
                continue
            matched = True
            if method != self.command:
                continue
            if auth and not self.authed:
                return self._json(401, {"error": "login required"})
            body = None
            if self.command in ("POST", "PUT") and not path.endswith("/upload"):
                try:
                    n = content_length(self.headers, MAX_JSON, "request too large")
                except ApiError as e:
                    return self._json(e.status, {"error": e.msg})
                raw = self.rfile.read(n) or b"{}"
                try:
                    # Deeply nested input raises RecursionError, not ValueError: answer 400 like any other bad body.
                    # NaN and Infinity are not JSON; refuse them rather than let Python's parser accept them.
                    body = json.loads(raw, parse_constant=_no_constant)
                    if not isinstance(body, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    return self._json(400, {"error": "body must be a JSON object"})
            record = unsafe and auth  # who did what: every logged-in change
            try:
                result = fn(self, mt, query, body)
                if record:
                    self._audit(path, 200, body)
                if result is not None:
                    self._json(200, result)
            except ApiError as e:
                if record:
                    self._audit(path, e.status, body)
                self._json(e.status, {"error": e.msg})
            except mf.McsError as e:
                if record:
                    self._audit(path, 400, body)
                self._json(400, {"error": str(e)})
            except subprocess.TimeoutExpired:
                self._json(504, {"error": "systemd did not answer in time"})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001
                log(f"{self.command} {path}: {type(e).__name__}: {e}")
                self._json(500, {"error": "internal error (see the MCSweb log)"})
            return
        self._json(405 if matched else 404, {"error": "not found"})

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _dispatch

    # -- static files --
    def _static(self, path: str) -> None:
        if self.command not in ("GET", "HEAD"):
            return self._json(405, {"error": "method not allowed"})
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        p = (WEB / rel).resolve()
        if WEB.resolve() not in p.parents or not p.is_file():
            return self._json(404, {"error": "not found"})
        ctype = {".ttf": "font/ttf", ".woff2": "font/woff2"}.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        # The font is large and never changes: let the browser keep it. Everything else is checked every time.
        self._send(200, p.read_bytes(), ctype, {"Cache-Control": "public, max-age=604800" if p.suffix.lower() in (".ttf", ".woff2") else "no-cache"})

    # -- streaming endpoints (registered below, outside the JSON router) --
    def stream_console(self, name: str, n: int) -> None:
        """The live console: the newest run only (#101), so each start begins clean. When the server starts again the
        page sees a new run id and opens a new stream."""
        r = runs(INSTANCES / name)
        proc = subprocess.Popen(["journalctl", "-f", "-n", str(n), "--no-pager"] + journal_args(name, r[-1][0] if r else None),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            fd, buf = proc.stdout.fileno(), b""
            while True:
                ready, _, _ = select.select([fd], [], [], 15)
                if not ready:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = os.read(fd, 65536)
                if not data:
                    break
                buf += data
                *lines, buf = buf.split(b"\n")
                texts = [t.encode("utf-8", "replace") for ln in lines if (t := journal_text(ln, name)) is not None]
                # One SSE event per line: a message with line breaks inside becomes several lines, each its own event.
                out = b"".join(b"data: " + ANSI.sub(b"", part).replace(b"\r", b"") + b"\n\n" for t in texts for part in t.split(b"\n"))
                if out:
                    self.wfile.write(out)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            proc.kill()
            proc.wait()

    def stream_backup(self, name: str, fname: str) -> None:
        p = backup_file(name, fname)
        size = p.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{p.name}"')
        self.end_headers()
        with open(p, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 1 << 20)


_orig_dispatch = Handler._dispatch


def _dispatch_streams(self):
    """Handle the two streaming GET endpoints, then fall back to the JSON router."""
    if self.command == "GET" and self._host_ok():
        self._check_session()
        url = urllib.parse.urlsplit(self.path)
        m = re.fullmatch(r"/api/instances/([^/]+)/console", url.path)
        b = re.fullmatch(r"/api/instances/([^/]+)/backups/([^/]+)", url.path)
        if m or b:
            if not self.authed:
                return self._json(401, {"error": "login required"})
            try:
                if m:
                    inst(m.group(1))
                    n = int(urllib.parse.parse_qs(url.query).get("n", ["200"])[0])
                    return self.stream_console(m.group(1), max(1, min(n, 2000)))
                return self.stream_backup(b.group(1), b.group(2))
            except ApiError as e:
                return self._json(e.status, {"error": e.msg})
            except ValueError:
                return self._json(400, {"error": "bad request"})
    return _orig_dispatch(self)


Handler.do_GET = Handler.do_HEAD = Handler.do_POST = Handler.do_PUT = Handler.do_DELETE = _dispatch_streams


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["key"], ["audit"]):
        print("Keys and the audit log are managed with: sudo MCSkey add|list|revoke <name> | audit", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="MCSweb", description="Local web interface for MCS. "
                                 "Keys and the audit log: sudo MCSkey.")
    ap.add_argument("--listen", default="127.0.0.1", help="address to bind (default 127.0.0.1; there is no TLS)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--allow-host", action="append", default=[], help="extra Host name to accept (reverse proxy / Tailscale)")
    a = ap.parse_args(argv)
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    for old in (OLD_TOKEN_FILE, CONF_DIR / "keys.json", CONF_DIR / "audit.log", CONF_DIR / "audit.log.1"):
        if old.exists():  # leftovers from earlier versions; keys now live in the settings folder (/etc/opt/magrathea from 0.10) and are never read from here
            old.unlink()
            log(f"removed old {old.name}")
    if not load_keys():
        log("no access keys yet. Make one on this server:  sudo MCSkey add <name>")
    ALLOWED_HOSTS.update(h.lower() for h in a.allow_host)
    if a.listen not in ("127.0.0.1", "::1", "localhost"):
        log(f"WARNING: listening on {a.listen} without TLS. Anyone who can reach the port can try to guess a key.")
    srv = Server((a.listen, a.port), Handler)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    log(f"listening on http://{a.listen}:{a.port}/  (keys: sudo MCSkey add <name>)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
