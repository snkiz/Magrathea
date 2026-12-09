"""mcspaths - the folders Magrathea uses, read from paths.conf next to this file.

Every Python tool imports this instead of writing /opt/magrathea or /opt/minecraft itself, so the
folders are set in one place (paths.conf) and an install can live somewhere else.

It reads only paths.conf, never an environment variable. Root-run tools (MCSkey, MCSrcon,
MCSoffbox, the key broker) import it, and a variable is something anyone running them can set.
paths.conf sits in the root-owned program folder, so the minecraft user and mods cannot change it.
The tools that run as minecraft may still let MCS_HOME override the data folder for tests;
that choice is made in those tools, not here.

Also gives VERSION: the Magrathea release this is, from the one-line VERSION file at the top
of the program folder.

Python 3 standard library only.
"""
from __future__ import annotations

import re
from pathlib import Path

LIB = Path(__file__).resolve().parent  # <program>/lib/MCS
PROGRAM = LIB.parents[1]               # <program>, two folders up

# The defaults, used for any name paths.conf leaves out (or if the file is missing).
_DEFAULTS = {
    "PREFIX": "/opt/magrathea",
    "MCS_HOME": "/opt/minecraft",
    "CONF_DIR": "/etc/opt/magrathea",
    "BIN_DIR": "/usr/local/bin",
    "MCUSER": "minecraft",
}
_LINE = re.compile(r"([A-Z_]+)=(\S*)")
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")  # what useradd accepts for a system user


def _read(conf: Path) -> dict[str, str]:
    """Needs: the path of a paths.conf. Gives: the defaults, overridden by the file's NAME=value lines.
    Comments and blank lines are skipped, names it does not know are ignored, and a folder that is
    not a full path (or a bad user name) stops the tool with an error instead of guessing."""
    values = dict(_DEFAULTS)
    try:
        text = conf.read_text(encoding="utf-8")
    except FileNotFoundError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.fullmatch(line)
        if not m:
            raise ValueError(f"{conf}: cannot read this line: {raw!r}")
        name, value = m.groups()
        if name not in values:
            continue
        if name == "MCUSER":
            if not _USER.fullmatch(value):
                raise ValueError(f"{conf}: MCUSER is not a valid user name: {value!r}")
        elif not value.startswith("/") or "/../" in value + "/":
            raise ValueError(f"{conf}: {name} must be a full path: {value!r}")
        values[name] = value.rstrip("/") or "/"
    return values


def _version() -> str:
    """Gives: the first line of <program>/VERSION, or "unknown" if it is missing or empty."""
    try:
        return (PROGRAM / "VERSION").read_text(encoding="utf-8").strip().splitlines()[0] or "unknown"
    except (OSError, IndexError):
        return "unknown"


_v = _read(LIB / "paths.conf")
PREFIX = Path(_v["PREFIX"])      # the program, owned by root
MCS_HOME = Path(_v["MCS_HOME"])  # servers, backups, settings; owned by MCUSER
CONF_DIR = Path(_v["CONF_DIR"])  # keys and root-only settings
BIN_DIR = Path(_v["BIN_DIR"])    # where the MCS commands are put on the PATH
MCUSER = _v["MCUSER"]            # the user the servers run as
VERSION = _version()
