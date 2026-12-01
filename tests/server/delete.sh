#!/bin/bash
# MCSdelete on a real install: refuses a server that starts at boot, stops a running server, keeps one checked
# final backup in backups/deleted, removes the folder and the old backups, and step two removes that backup.
# Run as root after setup (tests/run.sh setup). Works on a copy of 'smoke' called 'deltest'; 'smoke' is not touched.
# Takes about 2 minutes (it starts the copy once).
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
[[ $(id -u) -eq 0 ]] || { echo "run as root"; exit 2; }
S=deltest
D="$DATA_DIR/instance/$S"

### Set up: a copy of smoke, on its own game port, with one old backup
hr "making $S (a copy of smoke)"
systemctl stop "MCS@$S" 2>/dev/null; rm -rf "$D" "$DATA_DIR/backups/deleted/$S"-*
[[ -d "$DATA_DIR/instance/smoke" ]] || { echo "no smoke server: run tests/run.sh setup first"; exit 2; }
as_mc "cp -a '$DATA_DIR/instance/smoke' '$D' && rm -rf '$D/world' '$D/logs'"
as_mc "sed -i 's/^server-port=.*/server-port=25599/' '$D/server.properties'"
as_mc "'$PROG_DIR/bin/MCSbackup' now $S" >/dev/null
old=$(find "$DATA_DIR/backups/instance" -maxdepth 1 -name "$S-*.tar.gz" | wc -l)
chk "$S has an old backup to be removed" test "$old" -ge 1

### Root-only settings stop it
hr "refused while it starts at boot"
systemctl enable "MCS@$S" 2>/dev/null
out="$(printf '%s\n' "$S" | "$BIN_DIR/MCSdelete" "$S" 2>&1)"; rc=$?
chk "refused (exit 1)" test "$rc" -eq 1
chk "says what to run" grep -q "sudo systemctl disable MCS@$S" <<<"$out"
chk "the folder is still there" test -d "$D"
systemctl disable "MCS@$S" 2>/dev/null

### Wrong name typed
out="$(printf 'nope\n' | "$BIN_DIR/MCSdelete" "$S" 2>&1)"; rc=$?
chk "a wrong name typed changes nothing" test "$rc" -eq 1 -a -d "$D"

### Root running the tool itself is refused (files would end up root-owned)
python3 -I "$PROG_DIR/lib/MCS/mcsdelete.py" "$S" </dev/null >/dev/null 2>&1; rc=$?
chk "root running mcsdelete.py directly is refused" test "$rc" -eq 2 -a -d "$D"

### Step one, with the server running
hr "deleting $S while it runs"
systemctl reset-failed "MCS@$S" "MCS@$S.socket" 2>/dev/null
timeout 250 systemctl start "MCS@$S" || bad "could not start $S (the rest still runs)"
out="$(printf '%s\n' "$S" | "$BIN_DIR/MCSdelete" "$S" 2>&1)"; rc=$?
echo "$out" | sed 's/^/   | /'
chk "exit 0" test "$rc" -eq 0
chk "the server is stopped" test "$(systemctl is-active "MCS@$S")" != active
chk "the unit is not left failed" test "$(systemctl is-failed "MCS@$S")" != failed
chk "the folder is gone" test ! -e "$D"
chk "no hidden folder left" test -z "$(find "$DATA_DIR/instance" -maxdepth 1 -name ".deleting-$S-*")"
chk "the old backups are gone" test -z "$(find "$DATA_DIR/backups/instance" -maxdepth 1 -name "$S-*.tar.gz")"
chk "the schedule file is gone" test ! -e "$DATA_DIR/.config/MCS/backup/$S.json"
keep="$(find "$DATA_DIR/backups/deleted" -maxdepth 1 -name "$S-*" -type d | head -n 1)"
chk "a folder in backups/deleted" test -n "$keep"
chk "it holds one final backup" test "$(find "$keep" -name "$S-*.tar.gz" | wc -l)" -eq 1
chk "owned by minecraft" test "$(stat -c %U "$keep")" = minecraft
chk "the final backup reads back whole" bash -c 'tar -tzf "$1" >/dev/null' _ "$(find "$keep" -name "$S-*.tar.gz" | head -n 1)"
chk "smoke is untouched" test -d "$DATA_DIR/instance/smoke"

### Step two
hr "deleting the final backup"
chk "MCSdelete backups lists it" grep -q "${keep##*/}" <<<"$("$BIN_DIR/MCSdelete" backups 2>&1)"
printf '%s\n' "${keep##*/}" | "$BIN_DIR/MCSdelete" backups "${keep##*/}" >/dev/null 2>&1; rc=$?
chk "step two: exit 0 and gone" test "$rc" -eq 0 -a ! -e "$keep"

finish
