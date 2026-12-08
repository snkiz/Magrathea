# CLAUDE.md: start here

Read this file first in every new chat. These files are the project's memory. Chats come and go; the files don't.
**If the files and your memory disagree, the files win.**

## The maintainer's rule

**I don't commit, push or post anything I can't understand.**

Every change Claude suggests comes with a plain-English explanation of what it
does, good enough for me to read it and decide. If I can't follow it, it waits.

Why: I don't trust Claude's output by default. Anything with my name on it is my
responsibility, even when Claude is the one who got it wrong. I'm here to learn and
get things done, not to have Claude do it for me (boilerplate aside).

## What this is

**Magrathea**: a manager for Minecraft servers, built on systemd. Linux and systemd only. The commands keep the `MCS`
prefix (`MCSuser`, `MCSweb`, and so on). Licensed AGPL-3.0. Repo: https://github.com/snkiz/Magrathea

Read `docs/PRINCIPLES.md` for what the project is for and how it behaves, `INSTALL.md` for how it is installed,
and `SECURITY.md` for the trust model and how to report a problem.

## Where this started

`Archive-v1/` is the first version of this project, and it is the maintainer's own work. It is kept to show where
Magrathea began. It is not supported: do not install it and do not change it. The current version grew from its ideas (a dedicated
`minecraft` user, a sandboxed systemd unit, and a socket for the console).

## How Claude is used here

Much of the code, including the Python and the permission setup, was written with Claude Code. The design, the
decisions about what Magrathea does and does not do, and the testing on real machines are the maintainer's. The README
carries the plain version of this for readers.

## How to work here

- Warn, don't block. Where something is risky, say so plainly (caution tape) and let the person running the server
  decide. Safe defaults matter because some players are children.
- Say what you could not verify. If you are going from memory, say so, and offer to read the source.
- Keep personal details and private names out of the repo: no real names beyond the GitHub handle, no hostnames,
  addresses, local paths or test machine details.
- Anything that touches login or keys, the web server and its routes, the downloader, file paths, the unit files, the
  sudo shims or permissions needs a security look before it goes in. `docs/SECURITY-CHECKLIST.md` has the questions.
- The plan and notes are kept privately, outside this repo. Ask the maintainer for the current priorities.

## Where things are

- `mcs/lib/MCS/paths.conf` sets every folder Magrathea uses (`/opt/magrathea`, `/opt/minecraft`,
  `/etc/opt/magrathea`, `/usr/local/bin`) and the `minecraft` user. Scripts read it through `MCS.lib` (bash) or
  `mcspaths.py` (Python); don't write those folders into code. Changing them is for packagers only, and the file says
  so. `/opt/minecraft` is Minecraft's own layout and stays out of `/var/opt` on purpose. When a default folder
  changes, add the old one to `mcs/lib/MCS/moves.conf` and `mcsmigrate.sh` moves existing installs.
- `packaging/build.sh` makes the release zip and the .deb; `.github/workflows/release.yml` runs it and makes a draft
  release.
- `mcs/VERSION` is the release number. The web page, the downloader and the release notice read it.
- `MCSuser` installs and `MCSuninstall` removes. The commands themselves are in `mcs/bin/`.
- `tests/` are real-machine tests and they are destructive: throwaway machines only. `tests/README.md` explains the
  groups and `tests/run.sh`. Only `tests/safe/` runs on every push (`.github/workflows/lint.yml`); the full suite
  runs on GitHub by hand (`.github/workflows/tests.yml`).
- `docs/RELEASE-CHECKLIST.md` is what gets checked before a release is tagged.

## Issues: labels and milestones

Issues are drafted in chat and posted by the maintainer. Use the repo's own labels and milestones.

- Kind: `bug`, `enhancement`, `documentation`, `accessibility`.
- Area: `Backend`, `Backup`, `MCScommand`, `WebUI`, `Wiki`, `Packaging`, `Test-Unit` (the tests and CI; goes with the
  Test package and ci milestone).
- Triage: `duplicate`, `invalid`, `wontfix`, `question`, `help wanted`, `good first issue`.

Milestones come in three kinds. Check the live list on GitHub before sorting; this list can fall behind.

- **Buckets** hold related work. Nothing in a bucket has to be done at once, but the issues often share pieces, with
  each other and with other milestones, so look for overlap before starting one. Packaging, Loadouts (mod lists),
  Modrinth api key (the operator's personal key), Backups, WebUI Theme (palettes, seasonal themes, fonts), Test
  package and ci (cleaning up the tests and running them automatically).
- **Projects** are more focused, one feature or one kind of server, but still a bucket of sorts. Geyser - Floodgate
  (one-click and easy), Velocity support (caution tape: not safe bare to the internet), Worldgen (data packs and
  anything that happens at new world creation), Paper/hanger support, Curseforge support, Neoforge support, Fedora
  and atomic (the rpm, plus distrobox testing for atomic distros).
- **Next-n** is what the next release gets. Issues for it are moved or linked into Next-1 from their bucket or
  project.
