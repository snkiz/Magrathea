#!/usr/bin/env python3
"""Checks the EULA change check (#26) with a pretend EULA page: no network, and only a temporary folder is touched.

Safe to run anywhere:  python3 -I tests/safe/eula.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()  # stands in for the data folder, so EULA.token is written here
os.environ["MCS_HOME"] = data.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcseula as e  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


FILLER = "You may not distribute anything we have made without our permission. " * 100  # long enough to count


def page(words=FILLER, noise="1", boxes=1):
    """A page shaped like minecraft.net's: the EULA inside a legal-page box, tracking code and menus around it."""
    box = ('<div class="legal-page aem-GridColumn"><section><h1><b>Minecraft End(er)-User License Agreement<br />'
           f'</b></h1><p>{words}</p><script>var inside = "{noise}";</script><ul><li>Be nice.</li></ul></section></div>')
    return (f'<html><head><script>var tracking = "{noise}";</script></head><body><nav>Menu {noise}</nav>'
            + box * boxes + f'<footer>Cookie banner {noise}</footer></body></html>')


def reset():
    e.TOKEN.unlink(missing_ok=True)
    e.STATE.unlink(missing_ok=True)


quiet = []  # what the check would have written to the journal


### Reading the page
a, b = e.eula_text(page(noise="1")), e.eula_text(page(noise="2"))
check("the EULA text is found", a.startswith("Minecraft End(er)-User License Agreement"))
check("tracking code, menus and banners don't change the fingerprint", e.fingerprint(a) == e.fingerprint(b))
check("a script inside the EULA box is left out", "inside" not in a)
check("whitespace is squashed", e.eula_text(page(words=FILLER.replace(" ", "\n   "))) == a)
check("changed EULA words change the fingerprint", e.fingerprint(e.eula_text(page(words=FILLER + " New."))) != e.fingerprint(a))
check("no EULA box: nothing found", e.eula_text("<html><body>Access denied</body></html>") == "")
check("two EULA boxes: nothing found (odd page)", e.eula_text(page(boxes=2)) == "")
check("too little text: nothing found", e.eula_text(page(words="Short.")) == "")

### The token
fp_old, fp_new = e.fingerprint(a), e.fingerprint(e.eula_text(page(words=FILLER + " New.")))
reset()
check("no token: not agreed", not e.agreed())
check("no token: a check never writes a yes", e.apply(fp_old, quiet.append) == "none" and not e.agreed())

e.CONF_DIR.mkdir(parents=True, exist_ok=True)
e.TOKEN.write_text("true\n")  # what every install before #26 has
check("an old 'true' token still counts as agreed", e.agreed())
check("an old 'true' token is upgraded quietly", e.apply(fp_old, quiet.append) == "upgraded" and e.agreed())
check("the upgraded token keeps the fingerprint", e.read_token()["text"] == fp_old)
check("same text: nothing happens", e.apply(fp_old, quiet.append) == "same" and e.agreed() and not quiet)

check("changed text: reported", e.apply(fp_new, quiet.append) == "changed" and len(quiet) == 1)
check("changed text: the yes is removed, so the next new server asks", not e.agreed() and not e.TOKEN.exists())
s = e.load_state()
s["next"] = time.time() + 3600  # no check due, so notices() starts no network request
e.save_state(s)
n = e.notices(True, "0.8")
check("changed text: one notice, saying servers are not affected", len(n) == 1 and "not affected" in n[0]["text"])
check("the notice can be switched off", e.notices(False, "0.8") == [])

e.record_yes()
check("a new yes saves the new fingerprint and today's date",
      e.read_token()["text"] == fp_new and e.read_token()["date"] == time.strftime("%Y-%m-%d"))
check("after a new yes, no notice", e.notices(True, "0.8") == [])
check("and the next check finds nothing", e.apply(fp_new, quiet.append) == "same" and e.agreed())

### Failed checks are never a change
real_fetch = e.fetch_page
try:
    def offline(version):
        raise OSError("offline")
    e.fetch_page = offline
    check("offline: the check fails quietly", e.check("0.8") == "failed")
    check("offline: the yes is kept", e.agreed() and e.read_token()["text"] == fp_new)
    e.fetch_page = lambda version: "<html><body>Please enable JavaScript</body></html>"
    check("a page without the EULA: the check fails", e.check("0.8") == "failed")
    check("a page without the EULA: the yes is kept", e.agreed())
    check("after a failed check, try again in a few hours, not at once", not e.due())
finally:
    e.fetch_page = real_fetch

### Redirects go only to Mojang's own pages
for to, ok in (("https://www.minecraft.net/en-us/eula", True), ("http://www.minecraft.net/eula", False),
               ("https://evil.example/eula", False), ("https://127.0.0.1/", False)):
    try:
        allowed = e._SafeRedirect().redirect_request(e.urllib.request.Request(e.URL), None, 302, "Found", {}, to) is not None
    except e.urllib.error.HTTPError:
        allowed = False
    check(f"redirect to {to}: {'followed' if ok else 'refused'}", allowed == ok)

### The off switch the shell reads (web.json)
(e.CONF_DIR / "web.json").write_text('{"eula_check": false}')
check("web.json can switch the check off", not e.enabled())
(e.CONF_DIR / "web.json").write_text('not json')
check("a broken web.json leaves the check on (the safe default)", e.enabled())

### The web page's defaults: the check on, the message to players off
(e.CONF_DIR / "web.json").unlink()
import mcsweb as w  # noqa: E402
check("web page: the EULA check is on by default", w.web_settings()["eula_check"] is True)
check("web page: telling players in game is off by default", w.web_settings()["eula_say"] is False)
check("web page: the yes it reads is the install-wide token", w.eula_agreed() == e.agreed())

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
