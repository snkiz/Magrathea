#!/bin/bash
# A server that hangs while starting (#96): systemd stops it at TimeoutStartSec, and it must NOT be tried again
# every few minutes. Uses the 'smoke' server with its start timeout cut to 5 seconds for this test only (a
# drop-in under /run, which goes away at the next reboot and is removed at the end), so a normal start "hangs".
# Run as root after tests/install/full.sh fetch.  Takes about a minute.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
S="MCS@smoke.service"
DROP="/run/systemd/system/$S.d"
cleanup () { rm -rf "$DROP"; systemctl daemon-reload; systemctl reset-failed "$S" "MCS@smoke.socket" 2>/dev/null; }
trap cleanup EXIT

systemctl stop "$S" 2>/dev/null
mkdir -p "$DROP" && printf '[Service]\nTimeoutStartSec=5\n' > "$DROP/96-test-hang.conf"
systemctl daemon-reload

echo "-- start with a 5 second timeout, through MCSstart"
out="$("$BIN_DIR/MCSstart" smoke 2>&1)"; rc=$?
echo "$out" | sed 's/^/   /'
[[ $rc -ne 0 ]] && pass "MCSstart says the start failed" || bad "MCSstart said it worked"
grep -q "did not finish starting within" <<<"$out" && pass "MCSstart says it did not finish starting" ||
  bad "MCSstart gave no hang message"

echo "-- waiting 25 seconds: systemd would retry after 10"
sleep 25
state="$(systemctl show -p ActiveState --value "$S")"; sub="$(systemctl show -p SubState --value "$S")"
echo "   now: $state/$sub, Result=$(systemctl show -p Result --value "$S"), NRestarts=$(systemctl show -p NRestarts --value "$S")"
[[ "$state" != active && "$state" != activating ]] && pass "it was not started again" || bad "it was started again ($state/$sub)"
[[ "$(systemctl show -p Result --value "$S")" == timeout ]] && pass "systemd remembers it as a timeout" ||
  bad "Result is not timeout"
read -r _ e_result _ < "$DATA_DIR/instance/smoke/.mcs-ended"
[[ "${e_result:-}" == timeout ]] && pass "the run's end was written down as a timeout" || bad ".mcs-ended says ${e_result:-nothing}"
journalctl -u "$S" -n 30 --no-pager -o cat | grep -q "will not be tried again" && pass "the journal says why" ||
  bad "no line in the journal from MCS-ended"
finish
