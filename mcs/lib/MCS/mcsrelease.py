"""Is there a newer Magrathea release? (#52)

Asks GitHub for the list of Magrathea releases, at most once a day, and says whether one is newer than the version
installed. It never downloads or installs anything: updating stays a step the operator takes by hand.

What is sent, and where: one GET to api.github.com for snkiz/Magrathea's release list, with no login or token. GitHub
sees the server's address and the "Magrathea/<version>" user agent. Nothing else leaves the machine.

What is trusted from the answer: only the tag names that look like a plain version number (0.8, 1.2.3) and GitHub's
"pre-release" and "draft" marks. The link shown on the page is built here from the tag, not taken from the answer.

Pre-releases count only while the installed version is itself a pre-release (decided on #52): testers hear about
the next test build, operators on a full release only hear about full releases.

Any failure (offline, GitHub down, an odd answer) is quiet: no notice, no error, and the page never waits for it.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcspaths  # noqa: E402  the install folders, from paths.conf

REPO = "snkiz/Magrathea"
LIST_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
NOTES_URL = f"https://github.com/{REPO}/releases/tag/"  # + the tag
# The one-line VERSION file at the top of the program folder (/opt/magrathea/VERSION by default), agreed with #6.
VERSION_FILE = mcspaths.PROGRAM / "VERSION"
CHECK_EVERY = 24 * 3600   # seconds between checks that worked
RETRY_AFTER = 3 * 3600    # seconds before trying again after one that failed
TIMEOUT = 10              # seconds to wait for GitHub
MAX_ANSWER = 1 << 20      # 1 MiB: the release list is a few kB; anything bigger is not what we asked for
TAG_RE = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){0,3}")


def installed_version() -> str:
    """The installed version, or "" when the VERSION file is missing or odd (then nothing is checked)."""
    try:
        v = VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return v if TAG_RE.fullmatch(v) else ""


def as_tuple(tag: str) -> tuple[int, ...]:
    """'0.8' -> (0, 8). Trailing zeros dropped, so 1.0 and 1 compare equal."""
    parts = [int(p) for p in tag.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def newer_release(releases: list, installed: str) -> str:
    """The newest tag worth telling the operator about, or "" if there is none. Needs no network: the tests use it."""
    good = [r for r in releases if isinstance(r, dict) and not r.get("draft")
            and isinstance(r.get("tag_name"), str) and TAG_RE.fullmatch(r["tag_name"])]
    mine = next((r for r in good if as_tuple(r["tag_name"]) == as_tuple(installed)), None)
    on_pre = bool(mine and mine.get("prerelease"))
    best = ""
    for r in good:
        if r.get("prerelease") and not on_pre:
            continue
        if as_tuple(r["tag_name"]) > as_tuple(best or installed):
            best = r["tag_name"]
    return best


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect is treated as a failed check, never followed


_opener = urllib.request.build_opener(_NoRedirect)


def fetch_releases(installed: str) -> list:
    req = urllib.request.Request(LIST_URL, headers={
        "User-Agent": f"Magrathea/{installed} (https://github.com/{REPO})",
        "Accept": "application/vnd.github+json"})
    with _opener.open(req, timeout=TIMEOUT) as resp:
        if resp.status != 200:
            raise OSError(f"GitHub answered {resp.status}")
        data = resp.read(MAX_ANSWER + 1)
    if len(data) > MAX_ANSWER:
        raise OSError("answer too large")
    out = json.loads(data)
    if not isinstance(out, list):
        raise ValueError("not a list")
    return out


# In memory only: a restart of the web service checks again on the first page load.
_state = {"next": 0.0, "newer": "", "running": False}
_lock = threading.Lock()


def _check(installed: str) -> None:
    try:
        newer, wait = newer_release(fetch_releases(installed), installed), CHECK_EVERY
    except Exception:  # noqa: BLE001 - offline, GitHub down, odd answer: stay quiet and try later
        newer, wait = None, RETRY_AFTER
    with _lock:
        if newer is not None:
            _state["newer"] = newer
        _state["next"], _state["running"] = time.time() + wait, False


def notices(enabled: bool) -> list[dict]:
    """The notice to show, from the last check. Starts a check in the background when one is due."""
    installed = installed_version()
    if not enabled or not installed:
        return []
    with _lock:
        if not _state["running"] and time.time() >= _state["next"]:
            _state["running"] = True
            threading.Thread(target=_check, args=(installed,), daemon=True).start()
        newer = _state["newer"]
    if not newer or as_tuple(newer) <= as_tuple(installed):
        return []
    return [{"id": f"release:{newer}", "level": "info", "link": NOTES_URL + newer, "howto": None,
             "text": f"Magrathea {newer} is out (you have {installed}). Nothing has been changed: updating is up to you."}]
