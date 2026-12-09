#!/bin/bash
# packaging/build.sh: build the release files into dist/:
#   magrathea-<version>.zip    the program and its installer (unzip, then: cd magrathea-<version> && ./MCSuser)
#   magrathea_<version>_all.deb  the Debian/Ubuntu package
#   SHA256SUMS                 checksums of both (check with: sha256sum -c SHA256SUMS)
#
#   bash packaging/build.sh              builds what is COMMITTED, so the files match the commit a release is
#                                        tagged on. The release workflow runs this.
#   bash packaging/build.sh --worktree   builds the files as they are on disk now, saved changes included, to
#                                        try something before committing it. Never for a release.
#
# Runs on any Linux machine as a normal user; nothing here needs root or a paid service.
# The version comes from mcs/VERSION. Both files hold the same set of files: the ones GitHub's own source
# download has (.gitattributes leaves out the tests, docs and other repo-only files).
#
# Needs: git, sha256sum, visudo (the sudo package: it checks the helpers' sudo rule), and nFPM, the tool that
# makes the .deb. Get nFPM at the version below with Go, which checks the download against Go's public
# checksum database:
#   go install github.com/goreleaser/nfpm/v2/cmd/nfpm@v2.49.0
# (or download it from https://github.com/goreleaser/nfpm/releases and check it against that release's
# checksums.txt). Go puts it in ~/go/bin; this script looks there too.
set -euo pipefail
NFPM_VERSION=2.49.0   # the nFPM this was tested with; the release workflow installs exactly this one

repo="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$repo"
version="$(head -n 1 mcs/VERSION)"
# Debian version rules, roughly: starts with a digit; letters, digits and . + ~ after that.
[[ "$version" =~ ^[0-9][0-9A-Za-z.+~]*$ ]] || { echo "mcs/VERSION is not a usable version: '$version'" >&2; exit 1; }
nfpm="$(command -v nfpm || ls "$HOME/go/bin/nfpm" 2>/dev/null || true)"
[[ -n "$nfpm" ]] || { echo "nFPM is not installed. See the top of this file for how to get it." >&2; exit 1; }
"$nfpm" --version 2>/dev/null | grep -q "$NFPM_VERSION" ||
  echo "NOTE: this nFPM is not version $NFPM_VERSION, the one this was tested with. Carrying on." >&2
worktree=""
[[ "${1:-}" == --worktree ]] && worktree=1
if [[ -z "$worktree" && -n "$(git status --porcelain)" ]]; then
  echo "NOTE: you have uncommitted changes. They are NOT in these files: only what is committed is built." >&2
fi

rm -rf build dist
mkdir -p build dist

#############################################################################
### The files that go out, in a folder named after the release: build/magrathea-<version>
src="build/magrathea-$version"
if [[ -z "$worktree" ]]; then
  # git archive leaves out what .gitattributes marks export-ignore, the same as GitHub's download.
  git -c tar.umask=0022 archive --format=tar --prefix="magrathea-$version/" HEAD | tar -x -C build
else
  # The files on disk, new ones included, put into a throwaway git index (your real one is not touched) so
  # git archive can make the same choice from them. Nothing is committed and no branch changes.
  idx="$(mktemp)"; cp "$(git rev-parse --git-path index)" "$idx"
  GIT_INDEX_FILE="$idx" git add -A
  tree="$(GIT_INDEX_FILE="$idx" git write-tree)"; rm -f "$idx"
  git -c tar.umask=0022 archive --format=tar --prefix="magrathea-$version/" "$tree" | tar -x -C build
fi

#############################################################################
### The zip. Unzip on Linux keeps the commands executable.
# packaging/ is left out: it only builds these files (and needs a git clone to do it), so it's no use to someone
# installing from the zip. GitHub's own source download still has it, for packagers.
zip="dist/magrathea-$version.zip"
(cd build && zip -qrX "../$zip" "magrathea-$version" -x "magrathea-$version/packaging/*")
echo "made $zip"

#############################################################################
### The .deb: lay out the files where the package puts them, under build/root, then nFPM packs them.
root=build/root
prog="$root/opt/magrathea"
mkdir -p "$prog"
cp -r "$src"/mcs/. "$prog"/
# The package's paths.conf: the source copy with packaging/deb-paths.conf's folders written over it.
while IFS='=' read -r name value; do
  [[ "$name" =~ ^[A-Z_]+$ ]] || continue
  sed -i "s|^$name=.*|$name=$value|" "$prog/lib/MCS/paths.conf"
done < "$src"/packaging/deb-paths.conf
grep -q '^INSTALLED_BY=deb$' "$prog/lib/MCS/paths.conf" ||
  { echo "paths.conf was not updated for the .deb" >&2; exit 1; }
# Modes as MCSuser sets them: folders 755, files 644, the commands 755. Owners are set to root by nFPM.
find "$prog" -type d -exec chmod 755 {} +
find "$prog" -type f -exec chmod 644 {} +
chmod 755 "$prog"/bin/*
# The CurseForge key is put in by nFPM as root-only (mode 600), from outside the program tree.
cp "$src"/curseforge-project build/curseforge-project
# The units, polkit and sudo rules, the PATH setting and the commands: the same script MCSuser uses.
bash "$prog/lib/MCS/mcsfiles.sh" "$prog" "$prog/lib/MCS/paths.conf" "$root"
MAGRATHEA_VERSION="$version" MAGRATHEA_SRC="./$src" "$nfpm" package -f "$src"/packaging/nfpm.yaml -p deb -t dist/

#############################################################################
### Checksums
(cd dist && sha256sum -- * > SHA256SUMS)
echo
echo "Built in dist/:"
ls -l dist
