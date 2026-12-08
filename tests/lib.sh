#!/bin/bash
# Helpers shared by the test scripts. Not a test: each script loads it with
#   . "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
# Every script used to carry its own copy of these, with small differences.

### Where Magrathea is installed
# The same folders MCSuser uses, read from mcs/lib/MCS/paths.conf in this repo, so no script types them out.
# To test an install in other folders (the packager options), set any of MAGRATHEA_TEST_PREFIX, _HOME, _CONF
# or _BIN when starting the tests; install/full.sh passes them to MCSuser. Exported, so commands run through
# bash -c or su, and the Python checks (os.environ), see them too.
paths_get () {  # paths_get NAME: the value of NAME= in the repo's paths.conf
  sed -n "s/^$1=//p" "$(dirname "${BASH_SOURCE[0]}")/../mcs/lib/MCS/paths.conf" | tail -n 1
}
export PROG_DIR="${MAGRATHEA_TEST_PREFIX:-$(paths_get PREFIX)}"   # the program (default /opt/magrathea)
export DATA_DIR="${MAGRATHEA_TEST_HOME:-$(paths_get MCS_HOME)}"   # servers and backups (default /opt/minecraft)
export CONF_DIR="${MAGRATHEA_TEST_CONF:-$(paths_get CONF_DIR)}"   # keys and root settings (default /etc/opt/magrathea)
export BIN_DIR="${MAGRATHEA_TEST_BIN:-$(paths_get BIN_DIR)}"      # the MCS commands (default /usr/local/bin)
export UNIT_DIR="$(paths_get UNIT_DIR)"                           # the systemd units (default /etc/systemd/system)
export POLKIT_DIR="$(paths_get POLKIT_DIR)"                       # the polkit rule (default /etc/polkit-1/rules.d)

### Testing the .deb instead of MCSuser
# Set MAGRATHEA_TEST_DEB to a built package (packaging/build.sh makes one in dist/) and the installs in the tests
# use it instead of MCSuser. The folders that differ for the package come from packaging/deb-paths.conf.
export DEB=""
if [[ -n "${MAGRATHEA_TEST_DEB:-}" ]]; then
  DEB="$(readlink -f "$MAGRATHEA_TEST_DEB")"
  [[ -f "$DEB" ]] || { echo "MAGRATHEA_TEST_DEB: no such file: $MAGRATHEA_TEST_DEB" >&2; exit 2; }
  if [[ -n "${MAGRATHEA_TEST_PREFIX:-}${MAGRATHEA_TEST_HOME:-}${MAGRATHEA_TEST_CONF:-}${MAGRATHEA_TEST_BIN:-}" ]]; then
    echo "The .deb always uses its own folders: leave the MAGRATHEA_TEST_ folder settings out." >&2; exit 2
  fi
  deb_get () { sed -n "s/^$1=//p" "$(dirname "${BASH_SOURCE[0]}")/../packaging/deb-paths.conf" | tail -n 1; }
  BIN_DIR="$(deb_get BIN_DIR)"; UNIT_DIR="$(deb_get UNIT_DIR)"; POLKIT_DIR="$(deb_get POLKIT_DIR)"
fi
# The options to give MCSuser for those folders: empty for a default install.
MCSUSER_ARGS=()
[[ -n "${MAGRATHEA_TEST_PREFIX:-}" ]] && MCSUSER_ARGS+=(--prefix "$PROG_DIR")
[[ -n "${MAGRATHEA_TEST_HOME:-}" ]] && MCSUSER_ARGS+=(--home "$DATA_DIR")
[[ -n "${MAGRATHEA_TEST_CONF:-}" ]] && MCSUSER_ARGS+=(--conf "$CONF_DIR")
[[ -n "${MAGRATHEA_TEST_BIN:-}" ]] && MCSUSER_ARGS+=(--bin "$BIN_DIR")

# reinstall: installs Magrathea, or updates it, the way this run does: MCSuser, or the .deb. Needs root, and
# SUDO_USER set to a normal user (MCSuser needs one).
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
reinstall () {
  if [[ -n "$DEB" ]]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --reinstall "$DEB"
  else
    (cd "$REPO_DIR" && ./MCSuser "${MCSUSER_ARGS[@]}")
  fi
}

### The tests' own ports
# Not the real defaults (8080 for the web page), so a test run can't clash with a real install or an SSH
# tunnel on the same machine. install/full.sh moves the web service here for the tests, and teardown moves
# it back. Change it here and nowhere else.
export WEB_PORT=18080
B=http://localhost:$WEB_PORT

### Counting results
# Normally each part of a pipe runs in a copy of the shell, so a count made at the end of a pipe would be
# lost. lastpipe runs the last part in this shell instead, so tally's counts stick.
shopt -s lastpipe
passed=0
fail=0

# pass "what was checked" [detail]: prints a PASS line and counts it.
pass () { echo "PASS  $1"; passed=$((passed+1)); }
ok () { pass "$*"; }   # the older name, kept so the scripts read as before

# bad "what was checked" [detail]: prints a FAIL line, the detail indented under it, and counts it.
bad () {
  echo "FAIL  $1"
  [[ -n "${2:-}" ]] && echo "$2" | sed 's/^/        /'
  fail=$((fail+1))
}

# chk "what is checked" command...: runs the command; success is a PASS, anything else a FAIL.
chk () { local d="$1"; shift; if "$@"; then pass "$d"; else bad "$d"; fi; }

# tally: reads output from a pipe (the PASS and FAIL lines a Python check prints), shows it, and adds
# its PASS and FAIL lines to the count. A Python crash (Traceback) counts as one more FAIL.
# Use it at the end of a pipe:  python3 -I check.py | tally
tally () {
  local out p f
  out="$(cat)"
  [[ -n "$out" ]] && echo "$out"
  p=$(grep -c '^PASS' <<<"$out"); f=$(grep -c '^FAIL' <<<"$out")
  passed=$((passed+p)); fail=$((fail+f))
  grep -q Traceback <<<"$out" && bad "a Python check crashed (see the Traceback above)"
  return 0
}

# finish: prints the count and ends the script. Exit code is 0 when nothing failed, 1 otherwise.
finish () {
  echo
  echo "passed: $passed  failed: $fail"
  [[ $fail -eq 0 ]]
  exit $?
}

### Running things
# as_mc "command": runs a command as the minecraft user. Needs root.
as_mc () { su minecraft -s /bin/bash -c "$1"; }

# hr "title": a heading in the output, to make long runs easier to read.
hr () { echo; echo "=== $*"; }

### Talking to the web API
# Uses B (set above) and needs J (a temporary cookie file) set by the script.
# req METHOD PATH [json]: sends one request with the login cookie. Sets CODE (the HTTP status) and BODY.
req () {
  local m="$1" p="$2" d="${3:-}"
  local args=(-s -o "$J.body" -w '%{http_code}' -b "$J" -c "$J" -X "$m" -H 'X-MCS: 1' "$B$p")
  [[ -n "$d" ]] && args+=(-H 'Content-Type: application/json' --data "$d")
  CODE=$(curl "${args[@]}"); BODY=$(cat "$J.body")
}

# want "what was checked" CODE [text]: after req, a PASS when the status is CODE and BODY contains text.
want () {
  if [[ "$CODE" == "$2" ]] && { [[ -z "${3:-}" ]] || grep -q -- "$3" <<<"$BODY"; }; then
    pass "$1"
  else
    bad "$1 (got $CODE, wanted $2 ${3:-})" "$BODY"
  fi
}
