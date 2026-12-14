#!/bin/bash
# Runs the tests by group, in the right order. ONLY on a throwaway test machine: see tests/README.md.
#
#   bash tests/run.sh safe                     the safe group only (no root, touches nothing)
#   sudo SUDO_USER=$USER bash tests/run.sh setup      install Magrathea and make the 'smoke' server
#   sudo SUDO_USER=$USER bash tests/run.sh <group>    one group: install, server, web, backup, keys
#   sudo SUDO_USER=$USER bash tests/run.sh teardown   remove everything again (tests MCSuninstall, then sweeps up)
#   sudo SUDO_USER=$USER bash tests/run.sh all        setup, every group, teardown
#
# To test the .deb instead of MCSuser, build it (bash packaging/build.sh) and add its path:
#   sudo SUDO_USER=$USER MAGRATHEA_TEST_DEB=dist/magrathea_<version>_all.deb bash tests/run.sh all
#
# A group other than safe needs setup done first. Each script still runs on its own as before; this only
# saves typing them in order. At the end it lists which scripts failed.
set -u
T="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

### The groups, in the order they run. Each line is one script and how to run it.
# "root" runs it as root, "user" as the person who used sudo (they must be in the minecraft group, which
# setup adds them to). "look" runs it as root but ignores its exit code: those scripts print what they
# see without a count, so read their output by eye.
GROUP_install="root install/eula-regression.sh
root install/install-check.sh
root install/reinstall-links.sh
root install/migrate.sh"
GROUP_server="root server/init.sh
root server/safe-defaults.sh
root server/remote.sh
root server/helpers.sh
look server/failures.sh
root server/crash-stale-stop.sh
root server/start-hang.sh
root server/delete.sh
root server/velocity.sh"
GROUP_web="user web/web.sh
user web/web-defaults.sh
root web/modcheck.sh"
GROUP_backup="root backup/backup.sh
root backup/offbox.sh
root backup/offbox-disk.sh"
GROUP_keys="root keys/cred.sh"
# (Not called GROUPS: bash already uses that name for something else.)
ORDER="install server web backup keys"

failed=()

### Running
# run_one WHO SCRIPT [ARGS...]: runs one script and remembers it if it failed. Needs T and failed.
run_one () {
  local who="$1" script="$2" rc; shift 2
  local label="$script${1:+ $*}"
  echo; echo "##### $label"
  # </dev/null: a script must not read the rest of the group's list as its own input.
  case $who in
    user) runuser -u "$SUDO_USER" -- bash "$T/$script" "$@" </dev/null ;;
    look) bash "$T/$script" "$@" </dev/null; return 0 ;;
    *)    bash "$T/$script" "$@" </dev/null ;;
  esac
  rc=$?
  [[ $rc -eq 0 ]] || failed+=("$label (exit $rc)")
}

# run_group NAME: runs every script in one group, in order.
run_group () {
  local list="GROUP_$1" who script
  [[ -n "${!list:-}" ]] || { echo "no group called '$1'"; exit 2; }
  while read -r who script; do run_one "$who" "$script"; done <<<"${!list}"
}

# run_safe: the Python checks and the fetch smoke test. No root needed.
run_safe () {
  local f
  for f in "$T"/safe/*.py; do echo; echo "##### safe/${f##*/}"; python3 -I "$f" || failed+=("safe/${f##*/}"); done
  echo; echo "##### safe/fetch-smoke.sh"; bash "$T/safe/fetch-smoke.sh" || failed+=("safe/fetch-smoke.sh")
}

# need_root: stops with a message unless run with sudo from a normal user (MCSuser and the web tests need one).
need_root () {
  [[ $(id -u) -eq 0 && -n "${SUDO_USER:-}" && $SUDO_USER != root ]] && return
  echo "run with sudo from your own user:  sudo SUDO_USER=\$USER bash tests/run.sh $1"; exit 2
}

# full STAGE...: the stages of install/full.sh (install, create, fetch, teardown). They print, not count.
full () { local s; for s in "$@"; do run_one look install/full.sh "$s"; done; }

### Choosing what to run
# The first half of teardown tests the remover: MCSuninstall, or apt remove and purge for the .deb.
remover=install/uninstall.sh
[[ -n "${MAGRATHEA_TEST_DEB:-}" ]] && remover=install/deb-remove.sh
case "${1:-}" in
  safe)     run_safe ;;
  setup)    need_root setup; full install create fetch ;;
  teardown) need_root teardown; run_one root "$remover"; full teardown ;;
  all)      need_root all; run_safe; full install create fetch
            for g in $ORDER; do run_group "$g"; done
            run_one root "$remover"; full teardown ;;
  install|server|web|backup|keys) need_root "$1"; run_group "$1" ;;
  *) sed -n '2,14p' "$0"; exit 2 ;;
esac

### Summary
echo
if [[ ${#failed[@]} -eq 0 ]]; then
  echo "run.sh: every script passed"
else
  echo "run.sh: these scripts failed (read their FAIL lines above):"
  printf '  %s\n' "${failed[@]}"
  exit 1
fi
