#!/bin/bash
# The checks only a real player can do: a real Minecraft name looked up at Mojang, whitelisted and made an
# operator on the 'smoke' server, then that person joining with a real game client (the only step that
# signs in to Microsoft). MANUAL ONLY: no runner and no 'run.sh all' runs this.
#
# Run as root after setup (tests/run.sh setup):  sudo bash tests/play/play-check.sh
# The player name comes from, in this order: the MAGRATHEA_TEST_PLAYER variable, the PLAYER= line in
# tests/local.conf (ignored by git, so it never gets committed), or a question. Never put it in a script.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
T="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INST=smoke
S="MCS@$INST"
D=${DATA_DIR}/instance/$INST
FETCH=${PROG_DIR}/bin/MCSfetch

### Who is playing
# The variable wins, then local.conf (read as text, not run), then ask.
NAME="${MAGRATHEA_TEST_PLAYER:-}"
[[ -z $NAME && -f $T/local.conf ]] && NAME="$(sed -n 's/^PLAYER=//p' "$T/local.conf" | head -n 1)"
[[ -z $NAME ]] && read -r -p "Minecraft name of the player who will join: " NAME
[[ $NAME =~ ^[A-Za-z0-9_]{3,16}$ ]] || { echo "'$NAME' is not a Minecraft name (3-16 letters, numbers or _)"; exit 2; }
[[ -d $D ]] || { echo "no 'smoke' server: run  sudo SUDO_USER=\$USER bash tests/run.sh setup  first"; exit 2; }
PORT="$(sed -n 's/^server-port=//p' "$D/server.properties")"

# cleanup: takes the player off the whitelist and the operator list again, and stops the server.
cleanup () {
  if [[ -p /run/$S.stdin ]] && systemctl is-active --quiet "$S"; then
    printf 'deop %s\nwhitelist remove %s\n' "$NAME" "$NAME" > "/run/$S.stdin"; sleep 2
  fi
  timeout 200 systemctl stop "$S" 2>/dev/null
}
trap cleanup EXIT

### The name lookup (Mojang's public name-to-UUID address, no login)
nobody="zq$(head -c 7 /dev/urandom | od -An -tx1 | tr -d ' \n')"   # 16 characters, almost surely unused
OUT="$(su minecraft -s /bin/bash -c "$FETCH player $INST $nobody" 2>&1)"
[[ $? -ne 0 ]] && grep -q "Mojang has no player" <<<"$OUT" && pass "a name nobody has is refused" || bad "unknown name" "$OUT"

OUT="$(su minecraft -s /bin/bash -c "$FETCH player $INST $NAME --op" 2>&1)"
chk "the real name is looked up and whitelisted" grep -qi "whitelisted $NAME" <<<"$OUT"
# A real account's UUID is version 4 (random); a server in offline mode would make a version 3 one from the name.
chk "the whitelist entry has a real (not offline) UUID" python3 -I -c '
import json, sys
e = [x for x in json.load(open(sys.argv[1])) if x["name"].lower() == sys.argv[2].lower()]
sys.exit(0 if e and e[0]["uuid"][14] == "4" else 1)' "$D/whitelist.json" "$NAME"
chk "the player is an operator" grep -qi "\"name\": \"$NAME\"" "$D/ops.json"

### Joining with a real game client
since="$(date '+%Y-%m-%d %H:%M:%S')"
echo "starting the 'smoke' server (up to a few minutes)..."
timeout 280 systemctl start "$S" || { bad "the server did not start"; finish; }
echo
echo "Join with the game now: Multiplayer > Direct Connection > localhost:$PORT"
echo "(from another machine, use this machine's address instead of localhost)"
read -r -p "Press Enter once you are in the world. " _ </dev/tty
chk "the server saw the player join" bash -c "journalctl -u '$S' --since '$since' -o cat | grep -qi '$NAME joined the game'"
read -r -p "In the game, does /time set day work (you are an operator)? [y/n] " yn </dev/tty
[[ $yn == [yY]* ]] && pass "operator commands work in the game" || bad "operator commands did not work"

finish
