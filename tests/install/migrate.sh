#!/bin/bash
# Moving an install's folders (mcsmigrate.sh), on a real install with a running server.
#   1. MCSuser into the old 0.9 folders (/opt/mcs, /etc/MCS): a move away from today's defaults.
#   2. Plain MCSuser: the move back, the way a 0.9 install updates.
#   3. MCSuninstall, settings put back in /etc/MCS by hand (as 0.9's MCSuninstall leaves them), MCSuser: the
#      settings are found and moved with no installed paths.conf to say where they were.
# Each time: the server is stopped cleanly and started again, the settings arrive unchanged, the old folders are
# gone and the web page's port change (a drop-in naming the program folder) follows the move.
# Run as root after setup, on a throwaway machine. Script installs in the default folders only.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
[[ $(id -u) -eq 0 && -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]] ||
  { echo "run with sudo from your own user"; exit 2; }
if [[ -n "$DEB" || ${#MCSUSER_ARGS[@]} -gt 0 ]]; then
  echo "SKIP: this tests moving a script install in the default folders"; exit 0
fi
OLD_PROG=/opt/mcs; OLD_CONF=/etc/MCS
INST=smoke
DROPIN=/etc/systemd/system/MCSweb.service.d/test-port.conf
MARK="$CONF_DIR/migrate-test-marker"
for d in "$OLD_PROG" "$OLD_CONF"; do
  [[ -e "$d" ]] && { echo "$d is already there; this test needs it free"; exit 2; }
done
echo "marker $(date +%s)" > "$MARK"; chmod 600 "$MARK"
mark="$(cat "$MARK")"

# wait_active <unit>: up to 280 seconds for a unit started with --no-block to be running
wait_active () { for _ in $(seq 1 140); do systemctl is-active --quiet "$1" && return 0; sleep 2; done; return 1; }
# check_move <prog> <conf> <old prog> <old conf> <what>: the checks after each move
check_move () {
  chk "$5: program in $1" test -x "$1/bin/MCScreate" -a -f "$1/lib/MCS/paths.conf"
  chk "$5: old program folder $3 gone" test ! -e "$3"
  chk "$5: settings in $2, unchanged" test "$(cat "$2/migrate-test-marker" 2>/dev/null)" == "$mark"
  chk "$5: old settings folder $4 gone" test ! -e "$4"
  chk "$5: web port change points at $1" grep -q "$1/lib/MCS/mcsweb.py" "$DROPIN"
  chk "$5: units point at $1" grep -q "^ExecStart=$1/bin/MCS-run" /etc/systemd/system/MCS@.service
  chk "$5: $INST running again" wait_active "MCS@$INST"
  chk "$5: web page answers" bash -c "sleep 2; curl -s -o /dev/null http://127.0.0.1:$WEB_PORT/"
}

hr "start $INST"
timeout 280 systemctl start "MCS@$INST"
chk "$INST is running" systemctl is-active --quiet "MCS@$INST"

hr "1. MCSuser --prefix $OLD_PROG --conf $OLD_CONF"
since="$(date '+%Y-%m-%d %H:%M:%S')"
out="$(cd "$REPO_DIR" && ./MCSuser --prefix "$OLD_PROG" --conf "$OLD_CONF" 2>&1 </dev/null)"; rc=$?
grep -A6 'moves them' <<<"$out"
chk "1: exits 0" test "$rc" -eq 0
chk "1: said what moves" grep -q "program   $PROG_DIR -> $OLD_PROG" <<<"$out"
chk "1: $INST was stopped cleanly ('Saving' in its log)" \
  bash -c "journalctl -u MCS@$INST --since '$since' -o cat --no-pager | grep -q 'Saving'"
check_move "$OLD_PROG" "$OLD_CONF" "$PROG_DIR" "$CONF_DIR" 1

hr "2. plain MCSuser (the way a 0.9 install updates)"
out="$(cd "$REPO_DIR" && ./MCSuser 2>&1 </dev/null)"; rc=$?
grep -A6 'moves them' <<<"$out"
chk "2: exits 0" test "$rc" -eq 0
check_move "$PROG_DIR" "$CONF_DIR" "$OLD_PROG" "$OLD_CONF" 2

hr "3. settings left in $OLD_CONF after MCSuninstall"
printf 'uninstall\n' | "$PROG_DIR/MCSuninstall" >/dev/null 2>&1
chk "3: uninstalled, settings kept" test ! -e "$PROG_DIR" -a -d "$CONF_DIR"
mv -T "$CONF_DIR" "$OLD_CONF"
out="$(cd "$REPO_DIR" && ./MCSuser 2>&1 </dev/null)"; rc=$?
grep -A6 'moves them' <<<"$out"
chk "3: exits 0" test "$rc" -eq 0
chk "3: settings found and moved back, unchanged" test "$(cat "$MARK" 2>/dev/null)" == "$mark"
chk "3: $OLD_CONF gone" test ! -e "$OLD_CONF"

hr "put the test setup back (web page on the tests' port; MCSuninstall removed it)"
rm -f "$MARK"
bash "$(dirname "${BASH_SOURCE[0]}")/full.sh" install >/dev/null 2>&1
chk "web page answers again" bash -c "sleep 2; curl -s -o /dev/null http://127.0.0.1:$WEB_PORT/"
timeout 200 systemctl stop "MCS@$INST"
finish
