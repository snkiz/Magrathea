#!/usr/bin/env python3
"""Has Mojang changed the Minecraft EULA since the operator agreed to it? (#26)

One token for the whole install (EULA.token in the data folder) records the yes: the date it was given and a
fingerprint of the EULA text it was given to. At most once a day this fetches the EULA page, keeps only the EULA
text (no scripts, menus or cookie banners, so they can't cause false alarms), and fingerprints it.

If the text changed, only the token is removed. Existing servers are never touched: each keeps its own eula.txt and
keeps starting as before. The next NEW server asks for a yes again, and the web page shows a notice.

Rules this file keeps:
- Nothing here writes agreed=true except record_yes(), which runs only when a person has just said yes.
- A failed fetch, or a page we can't find the EULA text in, is never treated as a change. It stays quiet and tries
  again later.
- An old token that just says "true" (every install before #26) counts as current: the first check that works adds
  today's fingerprint to it without asking (decided on #26).

What is sent, and where: one GET to the EULA address (Mojang's aka.ms short link), with no cookies or login. Mojang
sees the server's address and the "Magrathea/<version>" user agent. Nothing else leaves the machine.

Used by the web page (notices) and by MCScreate (python3 mcseula.py check / agree).
"""
from __future__ import annotations

import datetime
import hashlib
import html.parser
import json
import os
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcspaths  # noqa: E402  the install folders, from paths.conf

URL = "https://aka.ms/MinecraftEULA"
# The data folder; MCS_HOME overrides it for the tests, as in mcsfetch. This file runs as the minecraft user.
HOME = Path(os.environ.get("MCS_HOME") or mcspaths.MCS_HOME)
CONF_DIR = HOME / ".config" / "MCS"
TOKEN = CONF_DIR / "EULA.token"       # the operator's yes, for the whole install
STATE = CONF_DIR / "eula-check.json"  # when we last looked, and what we saw: only this file, never the yes
CHECK_EVERY = 24 * 3600   # seconds between checks that worked
RETRY_AFTER = 3 * 3600    # seconds before trying again after one that failed
TIMEOUT = 15              # seconds to wait for the page
MAX_PAGE = 4 << 20        # 4 MiB: the page is a few hundred kB; anything bigger is not what we asked for


# --------------------------------------------------------------------------
# The token: the operator's yes
# --------------------------------------------------------------------------
def read_token() -> dict | None:
    """The saved yes as {"agreed", "date", "text"}, or None when there is none.
    An old token that is just "true" gives empty date and text (not known)."""
    try:
        raw = TOKEN.read_text(encoding="utf-8")
    except OSError:
        return None
    if raw.strip() == "true":
        return {"agreed": True, "date": "", "text": ""}
    fields = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    if fields.get("agreed") != "true":
        return None
    return {"agreed": True, "date": fields.get("date", ""), "text": fields.get("text", "")}


def agreed() -> bool:
    return read_token() is not None


def _write(path: Path, text: str) -> None:
    """Write a whole file in one step (a half-written token must never be read)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # The web page writes from more than one thread (a person's yes, the daily check), so the temp name carries
    # the thread too: two writes at once each finish whole, and the last one wins.
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o660)
    os.replace(tmp, path)


def _save_token(date: str, text: str) -> None:
    _write(TOKEN, "# The Minecraft EULA was agreed to for this whole install. Written by Magrathea; don't edit.\n"
                  f"agreed=true\ndate={date}\ntext={text}\n")


def record_yes() -> None:
    """Call ONLY right after a person said yes to the EULA. Saves today's date and the newest fingerprint we know."""
    _save_token(datetime.date.today().isoformat(), load_state().get("text", ""))


# --------------------------------------------------------------------------
# What we last saw (eula-check.json)
# --------------------------------------------------------------------------
def load_state() -> dict:
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return s if isinstance(s, dict) else {}


def save_state(s: dict) -> None:
    _write(STATE, json.dumps(s, indent=1) + "\n")


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------
class _LegalText(html.parser.HTMLParser):
    """Collects the words inside the page's legal-page box (where minecraft.net keeps the EULA, seen 2026-12-02).
    Everything outside it (menus, footers, scripts, tracking code that changes on every load) is ignored."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0      # how many tags deep we are inside the legal-page box; 0 = outside it
        self.skip = 0       # inside a <script> or <style> within the box
        self.found = 0      # how many legal-page boxes the page had (more than one is odd: we give up)
        self.words: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            return
        if self.depth:
            self.depth += 1
            self.skip += tag in ("script", "style")
        elif "legal-page" in (dict(attrs).get("class") or "").split():
            self.depth, self.found = 1, self.found + 1

    def handle_endtag(self, tag):
        if tag in self.VOID or not self.depth:
            return
        self.depth -= 1
        self.skip -= tag in ("script", "style") and self.skip > 0

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.words.append(data)


MIN_TEXT = 5000  # characters: the EULA text is about 16 000. Much less means we found the wrong thing.


def eula_text(page: str) -> str:
    """Only the EULA's own words from the page, with the whitespace squashed. "" when they can't be found,
    which counts as a failed check, never as a change."""
    p = _LegalText()
    try:
        p.feed(page)
        p.close()
    except Exception:  # noqa: BLE001 - a page we can't read is a failed check
        return ""
    text = unicodedata.normalize("NFC", " ".join(" ".join(p.words).split()))
    if p.found != 1 or len(text) < MIN_TEXT or "License Agreement" not in text[:300]:
        return ""
    return text


def fingerprint(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# The short link sends us on to minecraft.net. Redirects are followed only over https, and only to these hosts.
HOSTS = {"aka.ms", "www.minecraft.net", "minecraft.net"}


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or u.hostname not in HOSTS:
            raise urllib.error.HTTPError(newurl, code, "redirect to an unexpected place", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect)


def fetch_page(version: str) -> str:
    req = urllib.request.Request(URL, headers={"User-Agent": f"Magrathea/{version}"})
    # A plain user agent on purpose: tested 2026-12-02, minecraft.net let "Magrathea/0.8" through from Python but
    # refused curl with the longer "Magrathea/0.8 (https://github.com/...)" one.
    with _opener.open(req, timeout=TIMEOUT) as resp:
        if resp.status != 200:
            raise OSError(f"the EULA page answered {resp.status}")
        data = resp.read(MAX_PAGE + 1)
    if len(data) > MAX_PAGE:
        raise OSError("the EULA page is too large")
    return data.decode("utf-8", "replace")


# --------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------
def apply(current: str, log=print) -> str:
    """Compare the fingerprint just seen with the saved yes. Needs no network: the tests use it.
    Gives what happened: "none" (no yes saved yet), "same", "upgraded" (an old token got today's fingerprint),
    or "changed" (the token was removed, so the next new server asks again)."""
    s = load_state()
    s["text"] = current
    tok = read_token()
    if tok is None:
        result = "none"
    elif not tok["text"]:
        _save_token(tok["date"], current)  # the date stays unknown: we only know it was before today
        result = "upgraded"
    elif tok["text"] == current:
        result = "same"
    else:
        TOKEN.unlink(missing_ok=True)
        s["changed"] = datetime.date.today().isoformat()
        log("Magrathea: the Minecraft EULA text has changed since it was agreed to on "
            f"{tok['date'] or 'an earlier date'}. Existing servers are not affected; the next new server will ask "
            f"for a yes again. Read it at {URL}")
        result = "changed"
    if result in ("same", "upgraded"):
        s.pop("changed", None)  # a current yes is saved: no notice
    save_state(s)
    return result


def check(version: str, log=print) -> str:
    """Fetch the page and apply it. "failed" on any problem (never a change)."""
    try:
        text = eula_text(fetch_page(version))
        if not text:
            raise ValueError("no EULA text found on the page")
        result = apply(fingerprint(text), log)
        wait = CHECK_EVERY
    except Exception:  # noqa: BLE001 - offline, page moved, odd answer: stay quiet and try later
        result, wait = "failed", RETRY_AFTER
    s = load_state()
    s["next"] = time.time() + wait
    save_state(s)
    return result


def enabled() -> bool:
    """The web page's off switch (eula_check in web.json, on unless set to false). Shared with the shell."""
    try:
        return json.loads((CONF_DIR / "web.json").read_text(encoding="utf-8")).get("eula_check", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


def due() -> bool:
    return time.time() >= float(load_state().get("next", 0) or 0)


# --------------------------------------------------------------------------
# The web page's notice
# --------------------------------------------------------------------------
_lock = threading.Lock()
_running = {"now": False}


def _background(version: str, on_change) -> None:
    try:
        # The web service's stderr goes to its journal (journalctl -u MCSweb).
        if check(version, log=lambda m: print(m, file=sys.stderr, flush=True)) == "changed" and on_change:
            on_change()
    except Exception:  # noqa: BLE001 - a background check must never take the web page down
        pass
    finally:
        with _lock:
            _running["now"] = False


def notices(enabled: bool, version: str, on_change=None) -> list[dict]:
    """The notice to show. Starts a check in the background when one is due; the page never waits for it."""
    if not enabled:
        return []
    with _lock:
        if not _running["now"] and due():
            _running["now"] = True
            threading.Thread(target=_background, args=(version, on_change), daemon=True).start()
    changed = load_state().get("changed")
    if not changed or agreed():
        return []
    return [{"id": f"eula:{changed}", "level": "warn", "link": URL, "howto": None,
             "text": "Mojang has changed the Minecraft EULA. Your servers are not affected and keep running. "
                     "You'll be asked to accept the new text when you next make a server."}]


# --------------------------------------------------------------------------
# Command line, for MCScreate
# --------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:      # check now if one is due and the check is on; never fails the caller
        if enabled() and due():
            check(mcspaths.VERSION, log=print)
        return 0
    if argv[:1] == ["agreed"]:     # exit 0 when a current yes is saved
        return 0 if agreed() else 1
    if argv[:1] == ["agree"]:      # MCScreate calls this only right after the person typed yes
        record_yes()
        return 0
    print("usage: mcseula.py check | agreed | agree", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
