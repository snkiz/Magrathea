#!/bin/bash
# Web API checks for the safe defaults (whitelist, first operator, ports, players).
# Needs the full install and MCSweb running, plus network (Mojang name lookup).
# Run as a user in the minecraft group:  bash tests/web/web-defaults.sh
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
J="$(mktemp)"; trap 'rm -f "$J" "$J".*; $MCW revoke "$KEYNAME" >/dev/null 2>&1' EXIT
MCW="sudo ${BIN_DIR}/MCSkey"; KEYNAME="t$$"; TOKEN="$($MCW add "$KEYNAME" --quiet)"
I=${DATA_DIR}/instance

req POST /api/login "{\"key\":\"$TOKEN\"}"; want "login" 200
rm -rf $I/wd1 $I/wd2 2>/dev/null

req GET /api/newserver; want "newserver suggests a port" 200 '"port"'
PORT=$(grep -o '"port": [0-9]*' <<<"$BODY" | grep -o '[0-9]*')

req POST /api/instances '{"name":"wd1","agree":true,"op_name":"","port":'$PORT'}'; want "empty operator name refused" 400
[[ ! -d $I/wd1 ]] && pass "nothing created on refusal" || bad "wd1 left behind"
req POST /api/instances '{"name":"wd1","agree":true,"op_name":"x","port":'$PORT'}'; want "bad operator name refused" 400 "3-16"
req POST /api/instances '{"name":"wd1","agree":true,"op_name":"Notch","port":80}'; want "privileged port refused" 400 "1024"
req POST /api/instances '{"name":"wd1","agree":true,"op_name":"Notch","port":"abc"}'; want "non-numeric port refused" 400
req POST /api/instances '{"name":"wd1","agree":true,"op_name":"Notch","port":25565}'; want "port used by another server refused" 400 "already used"
[[ ! -d $I/wd1 ]] && pass "still nothing created" || bad "wd1 left behind after refusals"

req POST /api/instances '{"name":"wd1","agree":true,"op_name":"Notch","port":'$PORT'}'; want "create with port + operator" 200
grep -q "^server-port=$PORT" $I/wd1/server.properties && pass "port written" || bad "port not written"
grep -q '^white-list=true' $I/wd1/server.properties && pass "whitelist on" || bad "whitelist not on"
grep -q '"name": "Notch"' $I/wd1/whitelist.json && grep -q '"level": 4' $I/wd1/ops.json && pass "operator whitelisted" || bad "whitelist/ops missing"

req POST /api/instances/wd1/players '{"name":"Notch"}'; want "re-adding is harmless" 200
test "$(grep -c '"uuid"' $I/wd1/whitelist.json)" = 1 && pass "no duplicate entry" || bad "duplicate whitelist entry"
req POST /api/instances/wd1/players '{"name":"jeb_"}'; want "add a second player" 200 '"name": "jeb_"'
req POST /api/instances/wd1/players '{"name":"../../etc"}'; want "junk name refused" 400

# #54: look a player up (by name or UUID) before adding; the add carries the UUID that was shown
req GET "/api/instances/wd1/players/lookup?q=jeb_"; want "look up by name" 200 '"name": "jeb_"'
JEB=$(grep -o '"uuid": "[0-9a-f-]*"' <<<"$BODY" | head -1 | grep -o '[0-9a-f-]\{36\}')
grep -q '"listed": true' <<<"$BODY" && pass "look-up says jeb_ is already listed" || bad "look-up did not see jeb_ on the list"
req GET "/api/instances/wd1/players/lookup?q=${JEB//-/}"; want "look up by UUID without dashes" 200 '"name": "jeb_"'
grep -q '"skin": "data:image/png;base64,' <<<"$BODY" && pass "the skin came back as a picture" || echo "note: no skin picture (default skin or Mojang slow)"
req GET "/api/instances/wd1/players/lookup?q=../../etc"; want "junk look-up refused" 400
req POST /api/instances/wd1/players '{"name":"Notch","uuid":"00000000-0000-0000-0000-000000000000"}'; want "add refused when the UUID is not the one shown" 400 "different player"
req GET /api/instances/wd1/players; want "the list has both players" 200 '"name": "jeb_"'
req POST /api/instances/wd1/players/remove "{\"uuid\":\"$JEB\"}"; want "remove jeb_" 200
grep -q "$JEB" $I/wd1/whitelist.json && bad "jeb_ still in whitelist.json" || pass "jeb_ gone from whitelist.json"
req POST /api/instances/wd1/players/remove "{\"uuid\":\"$JEB\"}"; want "removing again is refused" 400
req PUT /api/settings '{"player_skins":false}'; want "skins can be turned off" 200
req GET "/api/skins/$JEB"; want "skins off: no picture" 200 '"off": true'
req PUT /api/settings '{"player_skins":true}'; want "skins back on" 200
req POST /api/instances/nope/players '{"name":"Notch"}'; want "unknown server 404" 404

req PUT /api/instances/wd1/properties '{"values":{"server-port":"25565"}}'; want "port clash on edit refused" 400 "already used"
req PUT /api/instances/wd1/properties '{"values":{"server-port":"'$PORT'"}}'; want "own port is fine" 200
req PUT /api/instances/wd1/properties '{"values":{"online-mode":"false"}}'; want "online-mode=false allowed, with a warning" 200 "does not check players"
req PUT /api/instances/wd1/properties '{"values":{"online-mode":"true"}}'; want "online-mode=true no warning" 200 '"warnings": \[\]'

rm -rf $I/wd1 2>/dev/null
finish
