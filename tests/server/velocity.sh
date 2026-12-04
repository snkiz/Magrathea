#!/bin/bash
# A Velocity proxy: made without EULA, world or whitelist, downloaded with velocity.toml written on its port,
# started and stopped by the same unit as a game server. Needs the full install, Java 21 and network.
# Creates and removes its own proxies (vel1, vel2).
# Run as root:  sudo bash tests/server/velocity.sh
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
I=${DATA_DIR}/instance
# Velocity 3.5.1 runs on Java 21, which every test machine has. The newest Velocity may need a newer Java.
VER=3.5.1
clean () {
  for v in vel1 vel2; do timeout 60 systemctl stop "MCS@$v" 2>/dev/null; systemctl reset-failed "MCS@$v" "MCS@$v.socket" 2>/dev/null; done
  rm -rf "$I/vel1" "$I/vel2"
}
trap clean EXIT
clean

hr "making one: no EULA, world, whitelist or server.properties"
as_mc "${PROG_DIR}/bin/MCSfetch proxy vel1 --port 25595" >/tmp/vel1.out 2>&1
chk "made" grep -q "a Velocity proxy on port 25595" /tmp/vel1.out
for f in eula.txt server.properties whitelist.json ops.json; do chk "no $f" test ! -e "$I/vel1/$f"; done
chk "small memory in service.conf" grep -qx 'RAM=-Xmx1G -Xms1G' "$I/vel1/service.conf"
chk "the next suggested port skips it" test "$(as_mc "${PROG_DIR}/bin/MCSfetch port")" != 25595
chk "a game server jar is refused" bash -c "! su minecraft -s /bin/bash -c '${PROG_DIR}/bin/MCSfetch jar vel1 --type paper -n' >/dev/null 2>&1"
chk "Velocity is refused in the smoke game server" bash -c "! su minecraft -s /bin/bash -c '${PROG_DIR}/bin/MCSfetch jar smoke --type velocity -n' >/dev/null 2>&1"

hr "downloading Velocity $VER"
as_mc "${PROG_DIR}/bin/MCSfetch versions velocity --limit 3" >/tmp/vel1.versions 2>&1
chk "PaperMC lists Velocity versions" grep -qE '^[0-9]+\.[0-9]+\.[0-9]+$' /tmp/vel1.versions
as_mc "${PROG_DIR}/bin/MCSfetch jar vel1 --type velocity --mc $VER" >/tmp/vel1.jar 2>&1
chk "jar downloaded and checked" grep -q "saved" /tmp/vel1.jar
chk "velocity.toml written on the chosen port" grep -qx 'bind = "0.0.0.0:25595"' "$I/vel1/velocity.toml"
chk "velocity.toml keeps Velocity's own comments" grep -q '^#' "$I/vel1/velocity.toml"
chk "still no server.properties (no settings step)" test ! -e "$I/vel1/server.properties"
chk "files stay in the minecraft group" test "$(stat -c '%U:%G' "$I/vel1/velocity.toml")" = "minecraft:minecraft"
chk "Folia is listed too" bash -c "su minecraft -s /bin/bash -c '${PROG_DIR}/bin/MCSfetch versions folia --limit 1' | grep -qE '^[0-9]'"

hr "MCSconf on a proxy makes no server.properties"
printf 'n\nn\n' | timeout 30 su minecraft -s /bin/bash -c "${PROG_DIR}/bin/MCSconf vel1" >/tmp/vel1.conf 2>&1
chk "says it is a proxy" grep -q "is a Velocity proxy" /tmp/vel1.conf
chk "no server.properties" test ! -e "$I/vel1/server.properties"

hr "start, console and stop, the same unit as a game server"
since="$(date '+%Y-%m-%d %H:%M:%S')"
if timeout 150 systemctl start MCS@vel1; then pass "started (systemd was told it is ready)"; else bad "start" "$(journalctl -u MCS@vel1 --since "$since" --no-pager -o cat | tail -n 30)"; fi
chk "status says it is up" test "$(systemctl show -p StatusText --value MCS@vel1)" = "Server is up"
chk "listening on 25595" bash -c "ss -ltn | grep -q ':25595 '"
lines () { journalctl -u MCS@vel1 --since "$since" -o cat | wc -l; }
before=$(lines); echo "glist" > /run/MCS@vel1.stdin; sleep 3
chk "the console reaches it (glist answers)" test "$(lines)" -gt "$before"
t0=$SECONDS
timeout 150 systemctl stop MCS@vel1
chk "stops cleanly" test "$(systemctl show -p Result --value MCS@vel1)" = success
chk "stops quickly (no game-server warning timer)" test $((SECONDS - t0)) -lt 30
chk "no 'say' or 'save-all' sent to Velocity" bash -c "! journalctl -u MCS@vel1 --since '$since' -o cat | grep -qiE 'unknown command|does not exist'"
echo "   what Velocity logged:"; journalctl -u MCS@vel1 --since "$since" --no-pager -o cat | grep -E 'Done|shutting|Shutting|Booting|ERROR' | sed 's/^/   /'

hr "MCScreate --proxy (the newest Velocity; a missing newer Java is only a warning)"
printf 'vel2\n\n' | timeout 180 su minecraft -s /bin/bash -c "${PROG_DIR}/bin/MCScreate --proxy" >/tmp/vel2.out 2>&1
chk "completes" grep -q "Velocity proxy vel2 is ready" /tmp/vel2.out
chk "asked no EULA question" bash -c "! grep -qi 'eula' /tmp/vel2.out"
chk "velocity.toml written" grep -q '^bind = "0.0.0.0:[0-9]*"' "$I/vel2/velocity.toml"
chk "no server.properties" test ! -e "$I/vel2/server.properties"

finish
