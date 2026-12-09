"""velocity.toml: reading and changing the few settings the web page shows for a Velocity proxy (#88).

Changed one line at a time, so Velocity's own comments, the order and everything Magrathea doesn't know stay as they
are. Only the settings listed in SETTINGS can be read or changed here, and only when the file already has them (a
newer or older Velocity may have other ones: those are left alone). Everything else stays in the file itself.

Not a full TOML reader on purpose: velocity.toml is one known file with "key = value" lines and [sections]. A line
this can't read with certainty is shown as "change it in the file", never guessed at.
"""
import hashlib
import re
from pathlib import Path

import mcsfetch as mf

# The settings, as "section.key" (no section: the top of the file), with their kind and limits.
# The order follows velocity.toml's own.
SETTINGS = {
    "bind": {"kind": "bind"},
    "motd": {"kind": "str", "max": 1000},
    "show-max-players": {"kind": "int", "min": 0, "max": 1000000},
    "online-mode": {"kind": "bool"},
    "force-key-authentication": {"kind": "bool"},
    "prevent-client-proxy-connections": {"kind": "bool"},
    "announce-forge": {"kind": "bool"},
    "kick-existing-players": {"kind": "bool"},
    "sample-players-in-ping": {"kind": "bool"},
    "enable-player-address-logging": {"kind": "bool"},
    "advanced.compression-threshold": {"kind": "int", "min": -1, "max": 65536},
    "advanced.login-ratelimit": {"kind": "int", "min": 0, "max": 600000},
    "advanced.connection-timeout": {"kind": "int", "min": 0, "max": 600000},
    "advanced.read-timeout": {"kind": "int", "min": 0, "max": 600000},
    "advanced.failover-on-unexpected-server-disconnect": {"kind": "bool"},
    "advanced.log-player-connections": {"kind": "bool"},
    "advanced.log-command-executions": {"kind": "bool"},
    "advanced.show-ping-requests": {"kind": "bool"},
    "advanced.accepts-transfers": {"kind": "bool"},
    "advanced.haproxy-protocol": {"kind": "bool"},
    "advanced.tcp-fast-open": {"kind": "bool"},
    "query.enabled": {"kind": "bool"},
    "query.port": {"kind": "int", "min": 1024, "max": 65535},
    "query.show-plugins": {"kind": "bool"},
    "ping-passthrough.version": {"kind": "bool"},
    "ping-passthrough.players": {"kind": "bool"},
    "ping-passthrough.description": {"kind": "bool"},
    "ping-passthrough.favicon": {"kind": "bool"},
    "ping-passthrough.modinfo": {"kind": "bool"},
}

SECTION_RE = re.compile(r"^\s*\[([A-Za-z0-9_.-]+)\]\s*(#.*)?$")
# key = value, then anything after the value (spaces and a comment) kept as it was
LINE_RE = re.compile(r'^(\s*)("?[A-Za-z0-9_.-]+"?)(\s*=\s*)("(?:[^"\\\n]|\\.)*"|true|false|-?\d+|\[[^\]\n]*\])(\s*(?:#.*)?)$')
BIND_VALUE_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}|\[[0-9A-Fa-f:]+\]):(\d{1,5})$")
CONTROL = re.compile(r"[\x00-\x1f\x7f\x85  ]")


def _path(d: Path) -> Path:
    return d / mf.VELOCITY_TOML


def _lines(d: Path) -> tuple[list[str], str]:
    """The file's lines, and the line ending it uses (kept when it is written back)."""
    p = _path(d)
    if not p.is_file():
        raise mf.McsError("this proxy has no velocity.toml yet: download its jar first (Mods & jar tab)")
    text = p.read_bytes().decode("utf-8")  # not read_text: that would hide Windows line endings
    return text.splitlines(), "\r\n" if "\r\n" in text else "\n"


def _walk(lines: list[str]):
    """Each "key = value" line as (index, "section.key", match). Keys in quotes are left out (only [servers] and
    [forced-hosts] use them, and those wait for "behind local proxy", #89)."""
    section = ""
    for i, line in enumerate(lines):
        s = SECTION_RE.match(line)
        if s:
            section = s.group(1)
            continue
        m = LINE_RE.match(line)
        if m and not m.group(2).startswith('"'):
            yield i, f"{section}.{m.group(2)}" if section else m.group(2), m, section


def _unquote(raw: str) -> str | None:
    """A TOML basic string's text. None if it uses an escape other than \\" and \\\\ (shown as "change it in the
    file" rather than risk changing what it says)."""
    body, bad = raw[1:-1], False

    def one(m):  # read left to right: a doubled backslash, then a letter, is a backslash and that letter
        nonlocal bad
        if m.group(1) not in '"\\':
            bad = True
        return m.group(1)
    text = re.sub(r"\\(.)", one, body)
    return None if bad else text


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _value(rule: dict, raw: str) -> str | None:
    """A setting's value as the page shows it, or None when its line holds something this won't read with certainty."""
    if rule["kind"] in ("str", "bind"):
        return _unquote(raw) if raw.startswith('"') else None
    if rule["kind"] == "bool":
        return raw if raw in ("true", "false") else None
    return raw if re.fullmatch(r"-?\d+", raw) else None


def read(d: Path) -> list[dict]:
    """The listed settings this file has, as the page's settings list: {key, value[, locked]}. Values are text:
    "true"/"false" for switches, digits for numbers, the plain text for a string (without its quotes)."""
    out = []
    for _, key, m, _section in _walk(_lines(d)[0]):
        if key in SETTINGS:
            value = _value(SETTINGS[key], m.group(4))
            out.append({"key": key, "value": m.group(4) if value is None else value} | ({"locked": True} if value is None else {}))
    return out


def servers(d: Path) -> dict:
    """The game servers the proxy sends players to, as the file lists them: {"servers": {name: address}, "try": [...]}.
    For showing only: changing them comes with "behind local proxy" (#89)."""
    found: dict = {"servers": {}, "try": []}
    for _, key, m, section in _walk(_lines(d)[0]):
        if section == "servers" and key == "servers.try" and m.group(4).startswith("["):
            found["try"] = re.findall(r'"([^"\\\n]*)"', m.group(4))
        elif section == "servers" and m.group(4).startswith('"'):
            found["servers"][key.split(".", 1)[1]] = _unquote(m.group(4)) or m.group(4)
    return found


def _encode(key: str, value: str, skip: str | None) -> str:
    """The text a new value takes in the file, or a refusal."""
    rule = SETTINGS[key]
    if not isinstance(value, str) or CONTROL.search(value):
        raise mf.McsError(f"{key}: one line of text, please")
    if rule["kind"] == "bool":
        if value not in ("true", "false"):
            raise mf.McsError(f"{key} must be true or false")
        return value
    if rule["kind"] == "int":
        if not re.fullmatch(r"-?\d{1,7}", value) or not rule["min"] <= int(value) <= rule["max"]:
            raise mf.McsError(f"{key} must be a whole number from {rule['min']} to {rule['max']}")
        return str(int(value))
    if rule["kind"] == "bind":
        b = BIND_VALUE_RE.match(value.strip())
        if not b:
            raise mf.McsError("bind must look like 0.0.0.0:25565 (an address, a colon, a port)")
        mf.check_port(int(b.group(2)), skip=skip)
        return _quote(value.strip())
    if len(value) > rule["max"]:
        raise mf.McsError(f"{key} is too long (at most {rule['max']} characters)")
    return _quote(value)


def write(d: Path, updates: dict, skip: str | None = None) -> None:
    """Change the listed settings, each on its own line. All are checked before anything is written; the file is
    replaced in one step. A setting the file doesn't have is refused, not added."""
    for key in updates:
        if key not in SETTINGS:
            raise mf.McsError(f"{key} can't be changed from the web page: change it in velocity.toml itself")
    new = {k: _encode(k, v, skip) for k, v in updates.items()}
    lines, end = _lines(d)
    seen = set()
    for i, key, m, _section in list(_walk(lines)):
        if key in new and key not in seen:
            if _value(SETTINGS[key], m.group(4)) is None:
                raise mf.McsError(f"{key}: its line in velocity.toml is not one Magrathea can change safely; "
                                  f"change it in the file itself")
            lines[i] = m.group(1) + m.group(2) + m.group(3) + new[key] + m.group(5)
            seen.add(key)
    missing = set(new) - seen
    if missing:
        raise mf.McsError(f"not in this velocity.toml: {', '.join(sorted(missing))}")
    mf.write_atomic(_path(d), end.join(lines) + end)


# --------------------------------------------------------------------------
# The chain: what sits behind the proxy, and where ViaVersion is (one copy in the chain)
# --------------------------------------------------------------------------
LOCAL = {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
# How ViaVersion shows up on a server: Magrathea's own record, or Modrinth's (ViaVersion; ViaFabric carries it inside)
VIA_KEYS = {"direct:viaversion": "ViaVersion", "modrinth:P1OZGk5p": "ViaVersion", "modrinth:YlKdE5VK": "ViaFabric"}
GEYSER_KEYS = {"direct:geyser": "Geyser", "modrinth:wKkoqHrH": "Geyser"}


def _has(d: Path, keys: dict, prefixes: tuple[str, ...]) -> str | None:
    """Which of these add-ons a server has, by its record or, for a jar put in by hand, by the file's name."""
    try:
        meta = mf.load_meta(d)
    except mf.McsError:
        meta = {}
    for k, name in keys.items():
        if k in meta.get("mods", {}):
            return name
    for sub in ("plugins", "mods"):
        if (d / sub).is_dir():
            for f in (d / sub).iterdir():
                low = f.name.lower()
                if low.endswith(".jar") and low.startswith(prefixes):
                    return next(n for n in ("ViaFabric", "ViaVersion", "Geyser") if low.startswith(n.lower()))
    return None


def has_via(d: Path) -> str | None:
    return _has(d, VIA_KEYS, ("viaversion", "viafabric"))


def has_geyser(d: Path) -> str | None:
    return _has(d, GEYSER_KEYS, ("geyser",))


def _has_file(d: Path, slugs: tuple[str, ...]) -> bool:
    """Is one of these add-ons there: by Magrathea's record (its slug) or by a jar's file name?"""
    try:
        mods = mf.load_meta(d).get("mods", {})
    except mf.McsError:
        mods = {}
    if any(m.get("slug", "").lower() in slugs for m in mods.values()):
        return True
    return any(f.name.lower().endswith(".jar") and f.name.lower().startswith(slugs)
               for sub in ("plugins", "mods") if (d / sub).is_dir() for f in (d / sub).iterdir())


def floodgate_key(d: Path) -> bytes | None:
    """The sha256 of Floodgate's key.pem: plugins/floodgate/ (Velocity, Paper) or config/floodgate/ (Fabric). Only
    compared, never shown: proxy and servers must hold the same key, or Bedrock players can't get in."""
    for where in ("plugins", "config"):
        p = d / where / "floodgate" / "key.pem"
        if p.is_file() and not p.is_symlink():
            return hashlib.sha256(p.read_bytes()).digest()
    return None


def _status_on(d: Path) -> bool | None:
    """enable-status in a game server's server.properties: True, False, or None when the file doesn't say."""
    p = d / "server.properties"
    if not p.is_file():
        return None
    m = re.search(r"^enable-status=(\S*)", p.read_text(encoding="utf-8", errors="replace"), re.M)
    return None if not m else m.group(1).strip().lower() != "false"


def _local_port(address: str) -> int | None:
    """The port of an address on this computer ("127.0.0.1:30066"), or None for one elsewhere."""
    m = re.fullmatch(r"\[?([^\]]+?)\]?:(\d{1,5})", address.strip())
    return int(m.group(2)) if m and m.group(1).lower() in LOCAL else None


def chain(d: Path, name: str) -> dict:
    """The proxy's servers, each matched to a server on this computer by its port, with where ViaVersion is and what
    to look at. Only reads files; changes nothing. Warns, never blocks: the operator decides."""
    listed = servers(d)
    ports = mf.used_ports(skip=name)
    proxy_via, geyser = has_via(d), has_geyser(d)
    proxy_floodgate = _has_file(d, ("floodgate",))
    proxy_key = floodgate_key(d) if proxy_floodgate else None
    rows, notes = [], []
    for sname, address in listed["servers"].items():
        port = _local_port(address)
        inst = ports.get(port) if port else None
        row = {"name": sname, "address": address, "instance": inst, "via": None, "status": None, "mc": ""}
        if inst:
            bd = mf.INSTANCES / inst
            meta = mf.load_meta(bd)
            row.update(via=has_via(bd), status=_status_on(bd), mc=f"{meta.get('type', '')} {meta.get('mc', '')}".strip())
            if meta.get("type") == "fabric" and not _has_file(bd, ("fabricproxy-lite",)):
                notes.append(f"{sname} is a Fabric server without FabricProxy-Lite. Fabric needs it to take the "
                             f"players' real accounts from the proxy.")
            if proxy_floodgate:
                if not _has_file(bd, ("floodgate",)):
                    notes.append(f"Floodgate is on the proxy but not on {sname}: Bedrock players need it on every "
                                 f"server behind the proxy.")
                elif proxy_key and floodgate_key(bd) != proxy_key:
                    notes.append(f"{sname}'s Floodgate key is not the proxy's. Copy key.pem from the proxy's "
                                 f"plugins/floodgate folder to {sname}'s Floodgate folder, or Bedrock players can't get in.")
        rows.append(row)
    with_via = [r for r in rows if r["via"]]
    if proxy_via and with_via:
        where = ", ".join(r["name"] for r in with_via)
        notes.append(f"ViaVersion is on the proxy and on {where}. Two copies in one chain change the version twice "
                     f"and players get odd errors. Keep the proxy's copy and take it off the servers.")
    if proxy_via:
        for r in rows:
            if r["status"] is False:
                notes.append(f"{r['name']} has enable-status=false. ViaVersion on the proxy asks each server its "
                             f"version that way; without an answer it takes it for Minecraft 1.13, and newer players "
                             f"get \"Outdated client\". Behind the proxy, turn enable-status on. A server that listens "
                             f"only on 127.0.0.1 (server-ip) stays out of strangers' sight either way.")
    return {"via": proxy_via, "geyser": geyser, "servers": rows, "try": listed["try"], "notes": notes}
