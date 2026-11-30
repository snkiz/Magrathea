#!/bin/bash
# Does running MCSuser over an install stay inside the data folder when minecraft has planted a link
# there? Needs MCS installed. Run as root on a throwaway machine only: it runs MCSuser, and for that
# run it moves the import folder aside and puts a link in its place.
set -u
[[ $(id -u) -eq 0 && -n "${SUDO_USER:-}" && "${SUDO_USER:-}" != root ]] || { echo "run with sudo from your own user (MCSuser needs one)"; exit 1; }
SRC="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
HOME_DIR=/opt/minecraft
fail=0
pass () { echo "PASS  $1"; }
bad () { echo "FAIL  $1"; [[ -n "${2:-}" ]] && echo "$2" | sed 's/^/        /'; fail=1; }

OUTSIDE="$(mktemp -d /opt/mcs-test-outside.XXXXXX)"; chmod 755 "$OUTSIDE"
KEEP="$(mktemp -d /root/mcs-test-keep.XXXXXX)"
cleanup () {
  [[ -L $HOME_DIR/import ]] && rm $HOME_DIR/import
  [[ -d $KEEP/import ]] && mv "$KEEP/import" $HOME_DIR/import
  rm -rf "$OUTSIDE" "$KEEP"
}
trap cleanup EXIT

mv $HOME_DIR/import "$KEEP/import" || exit 1
runuser -u minecraft -- ln -s "$OUTSIDE" $HOME_DIR/import || exit 1
OUT="$(bash "$SRC/MCSuser" 2>&1)"; RC=$?
[[ $RC -eq 0 ]] && pass "the install still finishes" || bad "MCSuser failed ($RC)" "$(tail -5 <<<"$OUT")"
[[ -z "$(ls -A "$OUTSIDE")" ]] && pass "nothing was made outside the data folder" || bad "root made things through the link" "$(ls -lA "$OUTSIDE")"
[[ "$(stat -c '%a %U' "$OUTSIDE")" == "755 root" ]] && pass "the outside folder's owner and mode are unchanged" || bad "the outside folder was changed" "$(stat -c '%A %U:%G' "$OUTSIDE")"
exit $fail
