#!/usr/bin/env python3
"""Checks the player look-up and skins (#54) without touching the network or the machine: Mojang's answers are
stood in for here. Public stand-in names only (Notch); never a real player's name.

Safe to run anywhere:  python3 -I tests/safe/player-skins.py
"""
import base64
import io
import json
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True  # leave no __pycache__ in the source tree
data = tempfile.TemporaryDirectory()  # stands in for the data folder
os.environ["MCS_HOME"] = data.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "mcs" / "lib" / "MCS"))
import mcsfetch as mf  # noqa: E402

failures = 0


def check(name, ok):
    global failures
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok


def png(w, h):
    """A blank PNG of the given size, made by hand so the test needs nothing installed."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\0" + b"\0" * (w * 4) for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


U = "069a79f444e94726a5befca90e38aaf5"  # Notch, the usual public stand-in
DASHED = mf._dashed(U)
skin = {"url": "http://textures.minecraft.net/texture/" + "ab" * 32, "metadata": {"model": "slim"}}
picture = {"bytes": png(64, 64)}
opened = []


def fake_api_get(platform, route="", params=None):
    if platform == "mojang-session" and route == f"/session/minecraft/profile/{U}":
        value = base64.b64encode(json.dumps({"textures": {"SKIN": skin}}).encode()).decode()
        return {"id": U, "name": "Notch", "properties": [{"name": "textures", "value": value}]}
    if platform == "mojang-profile" and route == "/users/profiles/minecraft/Notch":
        return {"id": U, "name": "Notch"}
    raise mf.NotFound("HTTP 404")


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class Opener:
    def open(self, req, timeout=0):
        opened.append(req.full_url)
        return Answer(picture["bytes"])


mf.api_get, mf._opener = fake_api_get, Opener()

### Looking a player up by name or by UUID
check("by name", mf.find_player("Notch", True) == (DASHED, "Notch"))
check("by UUID without dashes", mf.find_player(U, True) == (DASHED, "Notch"))
check("by UUID with dashes, any case", mf.find_player(DASHED.upper(), True) == (DASHED, "Notch"))
try:
    mf.find_player("0" * 32, True)
    check("an unknown UUID is refused", False)
except mf.McsError:
    check("an unknown UUID is refused", True)
try:
    mf.find_player(U, False)
    check("a UUID on an online-mode=false server is refused (it knows names only)", False)
except mf.McsError:
    check("a UUID on an online-mode=false server is refused (it knows names only)", True)
check("online-mode=false: a name gets the offline UUID, Mojang not asked", mf.find_player("Notch", False)[0] == mf.offline_uuid("Notch"))

### The skin: only from Mojang's texture host, only a skin-sized PNG
r = mf.player_skin(U)
check("the skin is asked for over https, from textures.minecraft.net", opened == ["https://textures.minecraft.net/texture/" + "ab" * 32])
check("the picture and the slim arms come back", r["png"] == picture["bytes"] and r["slim"] is True)
mf.player_skin(DASHED)
check("asked again within the hour: kept, not fetched again", len(opened) == 1)
mf._skins.clear()
skin["url"] = "http://example.com/texture/" + "ab" * 32
check("a skin address on any other host is ignored", mf.player_skin(U)["png"] is None and len(opened) == 1)
for what, body in (("something that is not a PNG", b"<html>no</html>"), ("a PNG that is not skin-sized", png(128, 128))):
    mf._skins.clear()
    skin["url"] = "http://textures.minecraft.net/texture/" + "cd" * 32
    picture["bytes"] = body
    check(f"{what} is dropped", mf.player_skin(U)["png"] is None)
mf._skins.clear()
picture["bytes"] = png(64, 32)
check("an old 64 x 32 skin is kept", mf.player_skin(U)["png"] == picture["bytes"])
check("the new Mojang hosts are on the allowed list", {"sessionserver.mojang.com", "textures.minecraft.net"} <= mf.ALLOWED_HOSTS)

### Adding, listing and removing on a stopped server
d = Path(data.name) / "instance" / "pl"
d.mkdir(parents=True)
(d / "server.properties").write_text("online-mode=true\nwhite-list=true\n")
try:
    mf.add_player(d, "Notch", expect="0" * 32)
    check("not added when the name now points at someone other than the player shown", False)
except mf.McsError:
    check("not added when the name now points at someone other than the player shown", True)
check("nothing written after a refused add", mf.list_players(d) == [])
mf.add_player(d, "Notch", op=True, expect=DASHED)
check("added as shown, and listed with the op mark", mf.list_players(d) == [{"uuid": DASHED, "name": "Notch", "op": True, "listed": True}])
mf.remove_player(d, DASHED)
check("remove takes them off the whitelist AND the operator list", mf.list_players(d) == [])
try:
    mf.remove_player(d, DASHED)
    check("removing someone not listed is refused", False)
except mf.McsError:
    check("removing someone not listed is refused", True)

print(f"\n{failures} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
