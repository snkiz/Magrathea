#!/bin/bash
# MCSuninstall on a real install: the dry run changes nothing, plain mode removes the program but keeps the data,
# the settings and the minecraft user (and MCSuser puts it all back), and --purge removes everything after
# making a final backup of each server into the operator's home folder.
# Run as root after setup (tests/run.sh setup). It is the first half of teardown: at the end nothing is left.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
[[ $(id -u) -eq 0 && -n "${SUDO_USER:-}" ]] ||
  { echo "run as root with SUDO_USER set (sudo SUDO_USER=\$USER ...)"; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
U="$PROG_DIR/MCSuninstall"   # the copy MCSuser puts in the program folder
[[ -x "$U" ]] || { echo "no $U: run tests/run.sh setup first (with this branch's MCSuser)"; exit 2; }
count_servers () { find "$DATA_DIR/instance" -mindepth 1 -maxdepth 1 -type d ! -name '.*' | wc -l; }
servers="$(count_servers)"

### Dry run
hr "dry run"
out="$("$U" --dry-run --purge 2>&1 </dev/null)"; rc=$?
chk "dry run exits 0" test "$rc" -eq 0
chk "dry run lists the program folder" grep -q "$PROG_DIR" <<<"$out"
chk "dry run changed nothing" test -d "$PROG_DIR" -a -d "$DATA_DIR" -a -f /etc/systemd/system/MCS@.service

### Wrong word
hr "a wrong word stops it"
out="$(printf 'nope\n' | "$U" 2>&1)"; rc=$?
chk "refused (exit 1)" test "$rc" -eq 1
chk "still installed" test -d "$PROG_DIR" -a -f "$BIN_DIR/MCScreate"

### Plain: the program goes, the data stays
hr "plain uninstall"
out="$(printf 'uninstall\n' | "$U" 2>&1)"; rc=$?
echo "$out" | tail -n 4
chk "exits 0" test "$rc" -eq 0
chk "program folder gone" test ! -e "$PROG_DIR"
chk "unit files gone" test ! -e /etc/systemd/system/MCS@.service -a ! -e /etc/systemd/system/MCSweb.service
chk "web page drop-in gone" test ! -e /etc/systemd/system/MCSweb.service.d
chk "commands gone" test ! -e "$BIN_DIR/MCScreate" -a ! -e "$BIN_DIR/MCSkey"
chk "polkit rule and PATH setting gone" test ! -e /etc/polkit-1/rules.d/50-mcs.rules -a ! -e /etc/profile.d/mcs.sh
chk "helpers' sudo rule gone" test ! -e /etc/sudoers.d/magrathea
chk "nothing of Magrathea's still loaded" test -z "$(systemctl list-units --plain --no-legend 'MCS*' 2>/dev/null)"
chk "data folder kept" test -d "$DATA_DIR/instance"
chk "settings kept" test -d "$CONF_DIR"
chk "minecraft user kept" id -u minecraft

### MCSuser puts it back
hr "MCSuser again"
(cd "$HERE" && ./MCSuser "${MCSUSER_ARGS[@]}") >/dev/null 2>&1
chk "reinstalled" test -x "$U" -a -f /etc/systemd/system/MCS@.service
chk "servers still there ($servers)" test "$(count_servers)" -eq "$servers"

### Purge, with the final backups
hr "purge"
home_dir="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
rm -rf "$home_dir"/magrathea-final-*
out="$(printf 'y\n%s\n' "$DATA_DIR" | "$U" --purge 2>&1)"; rc=$?
echo "$out" | tail -n 4
chk "exits 0" test "$rc" -eq 0
chk "data folder gone" test ! -e "$DATA_DIR"
chk "settings gone" test ! -e "$CONF_DIR"
chk "program folder gone" test ! -e "$PROG_DIR"
chk "minecraft user gone" bash -c '! id -u minecraft >/dev/null 2>&1'
chk "minecraft group gone" bash -c '! getent group minecraft >/dev/null'
final="$(find "$home_dir" -maxdepth 1 -type d -name 'magrathea-final-*' | head -n 1)"
chk "final backup folder made" test -n "$final"
if [[ -n "$final" ]]; then
  chk "one backup per server" test "$(find "$final" -name '*.tar.gz' | wc -l)" -eq "$servers"
  chk "owned by $SUDO_USER" test "$(stat -c %U "$final"/README.txt)" == "$SUDO_USER"
  chk "README says how to start it" grep -q 'nogui' "$final/README.txt"
  for f in "$final"/*.tar.gz; do chk "${f##*/} reads back" gzip -t "$f"; done
  rm -rf "$final"
fi
finish
