#!/bin/bash
# Regression: reinstalling the MCS files resets the template eula.txt to false
# while EULA.token survives. A new instance must still get eula=true.
# Run as root after tests/install/full.sh install:  SUDO_USER=$USER bash tests/install/eula-regression.sh
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
(cd "$HERE" && ./MCSuser) >/dev/null 2>&1
echo "token:    $(cat /opt/minecraft/.config/MCS/EULA.token)"
echo "template: $(grep -h '^eula=' /opt/mcs/lib/MCS/eula.txt)   (reset by reinstall, as expected)"
printf 'eulatest\n\nn\nn\nn\n' | su minecraft -s /bin/bash -c "/opt/mcs/bin/MCScreate" 2>&1 | grep -E "command not found|No desktop|ready"
echo "instance: $(grep -h '^eula=' /opt/minecraft/instance/eulatest/eula.txt)"
grep -q '^eula=true' /opt/minecraft/instance/eulatest/eula.txt && echo "PASS" || { echo "FAIL"; rc=1; }
rm -rf /opt/minecraft/instance/eulatest
exit "${rc:-0}"
