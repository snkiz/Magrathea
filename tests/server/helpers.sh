#!/bin/bash
# Helpers over SSH (issue #2): someone whose only extra group is minecraft may run the everyday MCS commands as
# minecraft, with their own password, and nothing as root. Also MCSstart and MCSstop on a real server.
# Needs the full install and a "smoke" server with a jar (tests/run.sh setup). Starts and stops that server.
# Makes a throwaway user with a password, removed when it ends.
# Run as root:  sudo bash tests/server/helpers.sh
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
[[ $(id -u) -eq 0 ]] || { echo "run as root"; exit 1; }
WHO=mcshelpertest
PW="$(head -c 18 /dev/urandom | base64 | tr -d '/+=')"
RULE=/etc/sudoers.d/magrathea
cleanup () { id $WHO >/dev/null 2>&1 && userdel -r $WHO >/dev/null 2>&1; }
trap cleanup EXIT

### The helper: a normal user whose only extra group is minecraft
cleanup
useradd -m -G minecraft $WHO || exit 1
echo "$WHO:$PW" | chpasswd
# as_helper COMMAND...: run as the helper. sudo inside reads the helper's password from stdin (-S). setsid takes
# away the terminal, so a sudo that would ask for a password on it fails instead of waiting for someone to type.
as_helper () { (cd / && printf '%s\n' "$PW" | setsid -w runuser -u $WHO -- "$@"); }
# helper_sudo ARGS...: what a shim does (sudo -u minecraft -H ...), as the helper, with their password.
helper_sudo () { as_helper sudo -S -p '' "$@"; }

hr "the sudo rule"
chk "MCSuser wrote $RULE" test -f "$RULE"
chk "it is root-owned and read-only (0440)" test "$(stat -c '%U %a' "$RULE")" == "root 440"
chk "visudo accepts it" visudo -cqf "$RULE"
list="$(sudo -l -U $WHO 2>&1)"
for t in MCScreate MCSimport MCSconf MCSfetch MCSproxy MCSbackup MCSstart MCSstop; do
  grep -q "$PROG_DIR/bin/$t" <<<"$list" && pass "helper may run $t" || bad "helper may not run $t" "$list"
done
for t in MCSdelete MCSweb MCSbrowse MCShelp; do
  grep -q "$PROG_DIR/bin/$t\b" <<<"$list" && bad "helper may run $t (should not)" "$list" || pass "$t is not in the rule"
done
grep -q '(minecraft)' <<<"$list" && pass "the rule runs things as minecraft" || bad "the rule does not say minecraft" "$list"
grep -Eq '\((root|ALL)' <<<"$list" && bad "the rule reaches root" "$list" || pass "nothing in the rule runs as root"

hr "what a helper can do"
out="$(helper_sudo -u minecraft -H "$PROG_DIR/bin/MCSfetch" list smoke 2>&1)"
[[ $? -eq 0 ]] && pass "helper runs MCSfetch list" || bad "helper cannot run MCSfetch list" "$out"
out="$(as_helper "$BIN_DIR/MCShelp" 2>&1 </dev/null)"
grep -q MCSstart <<<"$out" && pass "MCShelp runs as the helper, with no sudo, and lists MCSstart" || bad "MCShelp" "$out"
out="$(as_helper "$BIN_DIR/MCSbrowse" smoke 2>&1 </dev/null)"
grep -q "$DATA_DIR/instance/smoke" <<<"$out" && pass "MCSbrowse runs as the helper and shows the folder" || bad "MCSbrowse" "$out"
grep -q sudo "$BIN_DIR/MCSbrowse" && bad "the MCSbrowse shim still uses sudo" || pass "the MCSbrowse shim does not use sudo"

hr "what a helper cannot do"
out="$(helper_sudo -u root true 2>&1)" && bad "helper reached root" "$out" || pass "helper cannot run anything as root"
# Helpers act as the minecraft user, as a mod does. The sudo rule gives them no shell directly, and MCSconf's editor
# is nano in restricted mode, which can't run commands. (A jar they import still runs as minecraft: like any mod.)
out="$(helper_sudo -u minecraft -H /bin/sh -c true 2>&1)" && bad "helper ran a shell as minecraft" "$out" ||
  pass "the sudo rule gives a helper no shell"
grep -q 'nano --restricted' "$PROG_DIR/lib/MCS/MCS.lib" && pass "MCSconf's editor under sudo is nano --restricted" ||
  bad "MCSconf's editor under sudo is not restricted"
out="$(helper_sudo -u minecraft -H "$PROG_DIR/bin/MCSdelete" smoke 2>&1 </dev/null)" &&
  bad "helper ran MCSdelete" "$out" || pass "helper cannot run MCSdelete"
# These ask for sudo as root themselves; the helper has no root rule, so each one must fail.
out="$(as_helper "$BIN_DIR/MCSkey" add mcshelpertest 2>&1)" && bad "helper made a login key" "$out" ||
  pass "MCSkey add refuses a helper"
out="$(as_helper "$BIN_DIR/MCSrcon" enable smoke 2>&1)" && bad "helper switched RCON on" "$out" ||
  pass "MCSrcon enable refuses a helper"
out="$(as_helper "$BIN_DIR/MCSoffbox" set /tmp 2>&1)" && bad "helper set the off-box copy" "$out" ||
  pass "MCSoffbox set refuses a helper"

hr "MCSstart and MCSstop on a real server"
systemctl stop MCS@smoke 2>/dev/null
out="$(helper_sudo -u minecraft -H "$PROG_DIR/bin/MCSstart" smoke 2>&1)"; rc=$?
[[ $rc -eq 0 ]] && systemctl is-active --quiet MCS@smoke && pass "helper starts the server" || bad "helper start (exit $rc)" "$out"
grep -q 'systemctl start MCS@smoke.service' <<<"$out" && pass "MCSstart names the systemctl command" ||
  bad "MCSstart did not name the systemctl command" "$out"
out="$(helper_sudo -u minecraft -H "$PROG_DIR/bin/MCSstop" smoke 2>&1)"; rc=$?
[[ $rc -eq 0 ]] && ! systemctl is-active --quiet MCS@smoke && pass "helper stops the server" || bad "helper stop (exit $rc)" "$out"
grep -q 'systemctl stop MCS@smoke.service' <<<"$out" && pass "MCSstop names the systemctl command" ||
  bad "MCSstop did not name the systemctl command" "$out"
grep -q 'stopped cleanly' <<<"$out" && pass "MCSstop says the stop was clean (#48)" || bad "MCSstop did not say how it stopped" "$out"
out="$(as_mc "$PROG_DIR/bin/MCSstart no-such-server" 2>&1)" && bad "MCSstart on a missing server" "$out" ||
  pass "MCSstart refuses a server that does not exist"

finish
