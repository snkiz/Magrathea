#!/bin/bash
# The .deb's remove and purge on a real install: a running server is stopped cleanly first, remove takes the
# program away but keeps the servers, keys and the minecraft user (and installing again picks them up), and
# purge clears what the package set up but still keeps all of those. MCSuser and MCSuninstall refuse to touch
# a package install.
# Run as root after setup with the .deb (MAGRATHEA_TEST_DEB=dist/magrathea_<version>_all.deb tests/run.sh setup).
# It is the first half of teardown in a .deb run.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
[[ $(id -u) -eq 0 && -n "${SUDO_USER:-}" ]] ||
  { echo "run as root with SUDO_USER set (sudo SUDO_USER=\$USER ...)"; exit 2; }
[[ -n "$DEB" ]] || { echo "this tests the .deb: set MAGRATHEA_TEST_DEB"; exit 2; }
dpkg-query -W magrathea >/dev/null 2>&1 ||
  { echo "the package is not installed: run tests/run.sh setup first"; exit 2; }
INST=smoke
count_servers () { find "$DATA_DIR/instance" -mindepth 1 -maxdepth 1 -type d ! -name '.*' | wc -l; }
servers="$(count_servers)"
keys_sum () { [[ -f "$CONF_DIR/keys.json" ]] && sha256sum < "$CONF_DIR/keys.json"; }
keys="$(keys_sum)"

### The script tools leave a package install alone
hr "MCSuser and MCSuninstall refuse"
out="$(cd "$REPO_DIR" && ./MCSuser 2>&1 </dev/null)"; rc=$?
chk "MCSuser refuses" test "$rc" -ne 0
chk "MCSuser says to use apt" grep -q "apt" <<<"$out"
out="$(cd "$REPO_DIR" && ./MCSuninstall --prefix "$PROG_DIR" 2>&1 </dev/null)"; rc=$?
chk "MCSuninstall refuses" test "$rc" -ne 0
chk "MCSuninstall says apt remove" grep -q "apt remove magrathea" <<<"$out"

### Remove, with a server running
hr "apt remove, with $INST running"
since="$(date '+%Y-%m-%d %H:%M:%S')"
timeout 280 systemctl start "MCS@$INST"
chk "$INST is running before the remove" systemctl is-active --quiet "MCS@$INST"
out="$(DEBIAN_FRONTEND=noninteractive apt-get remove -y magrathea 2>&1)"; rc=$?
echo "$out" | tail -n 12
chk "remove exits 0" test "$rc" -eq 0
chk "it said it stopped the server" grep -q "Stopping 1 server" <<<"$out"
chk "$INST is stopped" bash -c "! systemctl is-active --quiet MCS@$INST"
chk "it was stopped cleanly (save-all sent, 'Saving' in its log)" \
  bash -c "journalctl -u MCS@$INST --since '$since' -o cat --no-pager | grep -q 'Saving'"
chk "program folder gone" test ! -e "$PROG_DIR"
[[ -e "$PROG_DIR" ]] && find "$PROG_DIR" | head -n 20 | sed 's/^/        left: /'
chk "commands gone" test ! -e "$BIN_DIR/MCScreate" -a ! -e "$BIN_DIR/MCSkey"
chk "unit files gone" test ! -e "$UNIT_DIR/MCS@.service" -a ! -e "$UNIT_DIR/MCSweb.service"
chk "nothing of Magrathea's still running" \
  test -z "$(systemctl list-units --plain --no-legend --state=active 'MCS*' 2>/dev/null)"
chk "servers kept ($servers)" test "$(count_servers)" -eq "$servers"
chk "settings kept" test -d "$CONF_DIR"
chk "login keys kept, unchanged" test "$(keys_sum)" == "$keys"
chk "minecraft user kept" id -u minecraft
chk "it says what it kept" grep -q "Kept on purpose" <<<"$out"
chk "it says how to delete them by hand" grep -q "userdel minecraft" <<<"$out"

### Installing again picks up where it left off
hr "install again"
out="$(reinstall 2>&1)"; rc=$?
chk "installs again" test "$rc" -eq 0 -a -x "$PROG_DIR/bin/MCScreate"
chk "servers still there ($servers)" test "$(count_servers)" -eq "$servers"
chk "login keys unchanged" test "$(keys_sum)" == "$keys"
chk "the web page is running again (it was running before the remove)" \
  bash -c 'sleep 3; systemctl is-active --quiet MCSweb'

### Purge: the package's own setup goes, the operator's things stay
hr "apt purge"
out="$(DEBIAN_FRONTEND=noninteractive apt-get purge -y magrathea 2>&1)"; rc=$?
echo "$out" | tail -n 12
chk "purge exits 0" test "$rc" -eq 0
chk "servers kept ($servers)" test "$(count_servers)" -eq "$servers"
chk "login keys kept, unchanged" test "$(keys_sum)" == "$keys"
chk "minecraft user kept" id -u minecraft
chk "the package's CurseForge key copy gone" test ! -e "$CONF_DIR/cred/curseforge-project"
chk "sudo rule and PATH setting gone (config files)" test ! -e /etc/sudoers.d/magrathea -a ! -e /etc/profile.d/mcs.sh
chk "unit changes (drop-ins) gone" test -z "$(find /etc/systemd/system -maxdepth 1 -name 'MCS*.d')"
chk "what started at boot gone" test -z "$(find /etc/systemd/system -path '*.wants/MCS*')"
finish
