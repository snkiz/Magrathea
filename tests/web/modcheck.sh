#!/bin/bash
# Mod dependency / Java / version checks. Needs the full install and MCSweb running. Run as root:
#   sudo bash tests/web/modcheck.sh
# Uses made-up jars for each kind of problem, and (if present) the real mods in the 'smoke' server.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
J="$(mktemp)"
LIBDIR=${PROG_DIR}/lib/MCS
T=$(mktemp -d)
cleanup () { ${BIN_DIR}/MCSkey revoke "mc$$" >/dev/null 2>&1; rm -rf "$T" "$J" "$J".*; }
trap cleanup EXIT

echo "-- version ranges and each kind of problem"
cat > $T/t.py <<'EOF'
import sys, json, zipfile, io, os
sys.path.insert(0, sys.argv[1])
import mcsmodcheck as c
from pathlib import Path
def t(d, ok): print(("PASS  " if ok else "FAIL  ") + d)

S = c.satisfies
t("exact version", S("1.21.11", "1.21.11") and not S("1.21.10", "1.21.11"))
t(">= and <", S("1.21.11", ">=1.21.11 <1.22") and not S("1.22", ">=1.21.11 <1.22"))
t("a pre-release lower bound is met by the release", S("1.21.11", ">=1.21.6-rc.1"))
t("tilde", S("1.21.11", "~1.21.4") and not S("1.22.0", "~1.21.4"))
t("caret", S("1.9.0", "^1.2.0") and not S("2.0.0", "^1.2.0"))
t("x ranges", S("1.21.5", "1.21.x") and not S("1.22.0", "1.21.x"))
t("a list means any of", S("1.20.1", [">=1.21", "1.20.1"]))
t("star matches anything", S("0.0.1", "*"))
t("a build suffix is ignored", S("0.3.6.0.0+1.21.11", ">=0.3"))
t("a version it cannot read is not called a problem", S("weird", ">=1.0"))
t("java 21 meets >=21 but not >=22", S("21.0.8", ">=21") and not S("21.0.8", ">=22"))

root = Path(sys.argv[2])
def jar(folder, name, files):
    p = root / folder; p.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p / name, "w") as z:
        for k, v in files.items(): z.writestr(k, v if isinstance(v, (str, bytes)) else json.dumps(v))
def fmj(id, ver="1.0", depends=None, **kw): return {"fabric.mod.json": {"id": id, "name": id.title(), "version": ver, "depends": depends or {}, **kw}}
# a made-up Fabric API: provides "fabric", carries a nested mod
inner = io.BytesIO()
with zipfile.ZipFile(inner, "w") as z: z.writestr("fabric.mod.json", json.dumps({"id": "fabric-resource-loader-v0", "version": "3.0"}))
jar("mods", "fabric-api.jar", {**fmj("fabric-api", "0.1", provides=["fabric"], jars=[{"file": "META-INF/jars/frl.jar"}]), "META-INF/jars/frl.jar": inner.getvalue()})
open(root / "java-home-release", "w")
(root / "jdk").mkdir(); (root / "jdk" / "release").write_text('JAVA_VERSION="21.0.8"\n')
jar("mods", "needs-api.jar", fmj("needsapi", depends={"fabric": "*", "fabricloader": ">=0.15", "fabric-resource-loader-v0": ">=3.0"}))
jar("mods", "needs-missing.jar", fmj("needsmissing", depends={"cloth-config": "*"}))
jar("mods", "needs-mixinextras.jar", fmj("needsmx", depends={"mixinextras": ">=0.5.0"}))
jar("mods", "new-mc.jar", fmj("newmc", depends={"minecraft": ">=1.22"}))
jar("mods", "new-java.jar", fmj("newjava", depends={"java": ">=22"}))
jar("mods", "libx.jar", fmj("libx", "1.0"))
jar("mods", "wants-libx2.jar", fmj("wantslibx2", depends={"libx": ">=2.0"}))
jar("mods", "breaker.jar", fmj("breaker", breaks={"libx": "*"}))
jar("mods", "forge-mod.jar", {"META-INF/mods.toml": "modLoader='javafml'"})
(root / "mods" / "broken.jar").write_bytes(b"not a zip at all")
jar("mods", "dup-a.jar", fmj("dupmod")); jar("mods", "dup-b.jar", fmj("dupmod"))
jar("mods", "clientside.jar", fmj("clientside", environment="client"))
jar("mods", "plain-lib.jar", {"readme.txt": "no metadata"})

probs = c.check(root, "1.21.11", str(root / "jdk"), "fabric")
by = {(p["file"], p["kind"]): p for p in probs}
t("bundled mods count as installed (Fabric API provides 'fabric' and its nested mods)", ("needs-api.jar", "missing-dep") not in by and ("needs-api.jar", "dep-version") not in by)
t("a missing mod is named plainly with where to find it", "Cloth Config" in by.get(("needs-missing.jar", "missing-dep"), {}).get("text", "") and "Add mods" in by[("needs-missing.jar", "missing-dep")]["fix"])
t("a missing mod carries its id and search words, for the Install and Search buttons (#22)", by[("needs-missing.jar", "missing-dep")].get("dep") == "cloth-config" and by[("needs-missing.jar", "missing-dep")].get("search") == "Cloth Config")
t("MixinExtras comes with Fabric Loader, so it is not missing", not any(p["file"] == "needs-mixinextras.jar" for p in probs))
t("wrong Minecraft version", ("new-mc.jar", "minecraft") in by and "1.21.11" in by[("new-mc.jar", "minecraft")]["text"])
t("Java too old for a mod", ("new-java.jar", "java") in by and "Java 21.0.8" in by[("new-java.jar", "java")]["text"])
t("an installed mod that is too old", ("wants-libx2.jar", "dep-version") in by)
t("two mods that cannot be used together", ("breaker.jar", "conflict") in by)
t("a Forge mod on a Fabric server", ("forge-mod.jar", "wrong-loader") in by)
t("a damaged jar", ("broken.jar", "broken") in by)
t("the same mod twice", any(p["kind"] == "duplicate" for p in probs))
t("a client-only mod is a gentle warning, not an error", by.get(("clientside.jar", "client-only"), {}).get("level") == "warn")
t("a jar with no metadata is left alone", not any(p["file"] == "plain-lib.jar" for p in probs))
t("healthy mods raise nothing", not any(p["file"] in ("fabric-api.jar", "libx.jar") for p in probs))
t("no check without a loader", c.check(root, "1.21.11", str(root / "jdk"), "") == [])

# Fabric Loader version (#23): a separate server, so the checks above run with the loader unknown, as before
lr = Path(sys.argv[2] + "-loader"); lr.mkdir()
L = c.fabric_loader_version
(lr / "service.conf").write_text("SERVER=launcher.jar\n")
with zipfile.ZipFile(lr / "launcher.jar", "w") as z:
    z.writestr("install.properties", "fabric-loader-version=0.18.1\ngame-version=1.21.11\n")
t("the loader version is read from install.properties in the server jar", L(lr) == "0.18.1")
(lr / "service.conf").write_text("SERVER=fabric-server-mc.1.21.11-loader.0.17.2-launcher.1.1.0.jar\n")
t("or from the file name Magrathea gives the jar", L(lr) == "0.17.2")
(lr / "service.conf").write_text("SERVER=../elsewhere/launcher.jar\n")
t("a SERVER path outside the server folder is not opened", L(lr) == "")
(lr / "service.conf").write_text("SERVER=custom.jar\n")
(lr / "libraries/net/fabricmc/fabric-loader/0.16.9").mkdir(parents=True)
t("or from the one loader in libraries/", L(lr) == "0.16.9")
(lr / "libraries/net/fabricmc/fabric-loader/0.18.1").mkdir()
t("two loaders in libraries/ means unknown, not a guess", L(lr) == "")
(lr / "service.conf").write_text("SERVER=launcher.jar\n")
jar("../" + lr.name + "/mods", "new-loader.jar", fmj("newloader", depends={"fabricloader": ">=0.19.0"}))
jar("../" + lr.name + "/mods", "old-ok.jar", fmj("oldok", depends={"fabricloader": ">=0.15", "fabric-loader": "*"}))
lp = {(p["file"], p["kind"]): p for p in c.check(lr, "1.21.11", str(root / "jdk"), "fabric")}
msg = lp.get(("new-loader.jar", "loader"), {}).get("text", "")
t("a mod that needs a newer Fabric Loader is flagged with both versions", "0.18.1" in msg and ">=0.19.0" in msg)
t("a mod the loader is new enough for raises nothing", not any(f == "old-ok.jar" for f, _ in lp))
t("no loader problem when the loader version is unknown", not any(p["kind"] == "loader" for p in probs))

# Paper plugins
jar("plugins", "econ.jar", {"plugin.yml": "name: Econ\nversion: 1\ndepend: [Vault, Other]\n"})
jar("plugins", "vault.jar", {"plugin.yml": "name: Vault\nversion: 1\n"})
pp = c.check(root, "1.21.11", str(root / "jdk"), "paper")
t("a Paper plugin that needs a plugin that is not there", any(p["kind"] == "missing-dep" and "Other" in p["text"] for p in pp) and not any("Vault" in p["text"] for p in pp))
EOF
python3 -I $T/t.py $LIBDIR $T/srv 2>&1 | sed -n '1,60p' | tally

echo "-- the real mods in the smoke server"
if [[ -d ${DATA_DIR}/instance/smoke/mods ]] && ls ${DATA_DIR}/instance/smoke/mods | grep -qi travel; then
  JH=$(grep '^JAVA_HOME=' ${DATA_DIR}/instance/smoke/service.conf | cut -d= -f2-)
  cat > $T/real.py <<'EOF'
import os, sys
sys.path.insert(0, sys.argv[1])
import mcsmodcheck as c
from pathlib import Path
p = c.check(Path(os.environ["DATA_DIR"]) / "instance" / "smoke", "1.21.11", sys.argv[2], "fabric")
for x in p: print("   found:", x["file"], "|", x["text"])
ok = [x["file"] for x in p if x["level"] == "bad"] == ["TrustedTravelFabric-1.1+1.21.11.jar"]
print(("PASS  " if ok else "FAIL  ") + "only Trusted Travel is flagged (it needs Fabric API); C2ME, Lithium and FerriteCore are fine")
EOF
  python3 -I $T/real.py $LIBDIR "$JH" 2>&1 | tally
else
  echo "SKIP  the smoke server no longer has the Trusted Travel jar (the problem was fixed)"
fi

echo "-- web API"
KEY="$(${BIN_DIR}/MCSkey add "mc$$" --quiet)"
curl -s -o /dev/null -b "$J" -c "$J" -H 'X-MCS: 1' -H 'Content-Type: application/json' --data "{\"key\":\"$KEY\"}" $B/api/login
CODE=$(curl -s -o "$J.b" -w '%{http_code}' -b "$J" -H 'X-MCS: 1' $B/api/instances/smoke/modcheck); [[ $CODE == 200 ]] && pass "modcheck endpoint answers" || bad "modcheck $CODE" "$(cat $J.b)"
CODE=$(curl -s -o "$J.b" -w '%{http_code}' -b "$J" -H 'X-MCS: 1' $B/api/instances/nope/modcheck); [[ $CODE == 404 ]] && pass "unknown server is a 404" || bad "unknown server gave $CODE"
for f in '../../etc/passwd' 'mods/x.jar' '-x.jar' 'x.txt'; do  # "Install what it needs" takes a bare jar name only
  CODE=$(curl -s -o "$J.b" -w '%{http_code}' -b "$J" -H 'X-MCS: 1' -H 'Content-Type: application/json' --data "{\"file\":\"$f\"}" $B/api/instances/smoke/mods/needs)
  [[ $CODE == 400 ]] && pass "needs refuses the name $f" || bad "needs took $f ($CODE)" "$(cat $J.b)"
done
if ls ${DATA_DIR}/instance/smoke/mods | grep -qi travel; then
  curl -s -b "$J" -H 'X-MCS: 1' $B/api/notices | grep -q '"id": "mods:smoke:missing-dep' && pass "the problem reaches the Notices list" || bad "no mod notice" "$(curl -s -b $J -H 'X-MCS: 1' $B/api/notices | head -c 400)"
fi

finish
