#!/bin/bash
# Helpers shared by the test scripts. Not a test: each script loads it with
#   . "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
# Every script used to carry its own copy of these, with small differences.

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
