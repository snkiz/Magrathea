# Release checklist

For the maintainer. Like the rest of `docs/`, it is left out of release downloads (`export-ignore`).
Tags are a plain version number with no "v" (`0.8`, `1.0`). A release is pinned to its tag: push first, then publish.

This list points at the project's other rules instead of repeating them. `CLAUDE.md` holds how work is done here;
`docs/SECURITY-CHECKLIST.md` holds the security questions.

## 1. Scope

- [ ] The milestone for this release has no open issues, or the ones left are moved on with a reason.
- [ ] Every change in it was merged through a reviewed pull request (`CLAUDE.md`, "The maintainer's rule").

## 2. Version

- [ ] `mcs/VERSION` is the new version, on one line, matching the tag exactly. The installer copies it to the program
      folder; the web page, the downloader's user agent and the release notice all read it from there.
- [ ] `mcs/lib/MCS/paths.conf` still has the default folders (`/opt/magrathea`, `/opt/minecraft`,
      `/etc/opt/magrathea`, `/usr/local/bin`, `minecraft`, `INSTALLED_BY=MCSuser`). Nothing left over from a
      custom-prefix test.
- [ ] If a default folder changed, the old one is in `mcs/lib/MCS/moves.conf` with this release number.

## 3. Tests

- [ ] Lint passes on the release commit (the `Lint` workflow: line endings, shell and Python parse, shellcheck,
      the safe tests).
- [ ] A full hosted run passes: Actions > "Tests (hosted runner trial)" > Run workflow, folders left empty.
- [ ] A hosted run with custom folders passes too, if this release touched `paths.conf`, `mcspaths.py` or the
      installer.
- [ ] A hosted run with "Test the .deb package" ticked passes, if this release touched the installer, the shared
      install scripts (`mcsfiles.sh`, `mcssetup.sh`, `mcsmigrate.sh`) or `packaging/`.
- [ ] A full run on the WSL test box passes: `sudo SUDO_USER=$USER bash tests/run.sh all`. Never on a real server.
- [ ] `tests/play/play-check.sh` by hand with a real game client, if joining, the whitelist or ops changed.
- [ ] The test box is cleaned up afterwards (the last item under "Always" in the security checklist).

## 4. Security

- [ ] `docs/SECURITY-CHECKLIST.md`: "Always", then every section this release touched.
- [ ] `SECURITY.md`: the findings table is up to date. A fixed security problem stays out of public view until the
      release is out ("How we disclose").

## 5. Docs

- [ ] `INSTALL.md` matches what the installer does now: packages, folders, the "Updating" steps.
- [ ] `mcs/lib/MCS/help.txt` (what `MCShelp` shows) lists every command and option, with the right folders.
- [ ] `README.md`: what it does, FAQ, and anything the release adds or drops.
- [ ] No real names, hostnames, addresses or local paths crept into any of it.

## 6. Release notes

- [ ] Drafted outside the repo, one line per paragraph (GitHub turns every line break into a real break).
- [ ] What changed, in plain words, with the issues it closes linked.
- [ ] Updating: "pull the new files and run `./MCSuser` again"; say if the web page restarts or anything needs doing
      by hand (re-running `MCSuser` to get a fixed polkit rule, for example).
- [ ] Says so plainly if it fixes a security problem, and that operators should update.
- [ ] Tested line: which runs passed (hosted, custom folders, WSL, play) and what was not tested.

## 7. Publish

- [ ] Push to `main`, then tag the version (no "v") and publish the release from the tag.
- [ ] Pre-release box ticked only for a test build. The release notice (#52) tells operators on a full release only
      about full releases; testers on a pre-release also hear about the next pre-release.
- [ ] The tag is a plain number. The release notice ignores any tag that isn't (`1.0-rc1`, `v1.0`), so nobody would
      hear about it.
- [ ] Download the source zip from the release and check `tests/`, `docs/`, `Archive-v1/` and `CLAUDE.md` are not in it.
- [ ] Next day, an install on the previous version shows the new-release notice on the web page (with the check
      left on in `web.json`).

## 8. After

- [ ] The GitHub wiki is updated to match the release: new and changed commands, settings and pages, and anything
      it drops. The wiki has no pull requests; every push to it goes live.
- [ ] Issues the release fixes are closed and the milestone is closed.
- [ ] Install the release on the real server by hand, from the download, the way an operator would.
