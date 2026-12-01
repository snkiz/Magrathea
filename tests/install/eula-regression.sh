#!/bin/bash
# Regression: reinstalling the MCS files resets the template eula.txt to false
# while EULA.token survives. A new instance must still get eula=true.
# Run as root after tests/install/full.sh install:  SUDO_USER=$USER bash tests/install/eula-regression.sh
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
(cd "$HERE" && ./MCSuser "${MCSUSER_ARGS[@]}") >/dev/null 2>&1
echo "token:    $(cat ${DATA_DIR}/.config/MCS/EULA.token)"
echo "template: $(grep -h '^eula=' ${PROG_DIR}/lib/MCS/eula.txt)   (reset by reinstall, as expected)"
printf 'eulatest\n\nn\nn\nn\n' | su minecraft -s /bin/bash -c "${PROG_DIR}/bin/MCScreate" 2>&1 | grep -E "command not found|No desktop|ready"
echo "instance: $(grep -h '^eula=' ${DATA_DIR}/instance/eulatest/eula.txt)"
grep -q '^eula=true' ${DATA_DIR}/instance/eulatest/eula.txt && echo "PASS" || { echo "FAIL"; rc=1; }
rm -rf ${DATA_DIR}/instance/eulatest
exit "${rc:-0}"
