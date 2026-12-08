#!/usr/bin/env python3
"""MCSdelete - delete a server, in two steps on purpose. Python 3 stdlib only.

  MCSdelete <server>              step one: the server goes, one final backup stays
  MCSdelete --server backups      the same, for a server that happens to be called "backups"
  MCSdelete backups               list what deleted servers left behind
  MCSdelete backups <folder>      step two: delete that final backup for good
  MCSdelete restore <folder>      undo step one: put that server back under its old name

Step one, in order. Any failure before the server folder goes leaves everything as it was
(except that the server stays stopped, and it says so):
  1. checks: a real server folder (not a link), not set to start at boot, no remote control allowed;
  2. shows what will go, then the operator types the server name to confirm;
  3. takes the backup lock, so no backup or restore of it can start halfway through;
  4. stops the server;
  5. takes a final backup and reads it back end to end (the normal backup code does both);
  6. moves that final backup, and the server's backup schedule, into backups/deleted/<server>-<date-time>/;
  7. deletes the server folder and its older backups, which frees the space they took.

Why a separate folder for the final backup: a new server with the same name starts with no backups,
and pruning (which only looks in backups/instance) can never remove it.
Off-box copies (MCSoffbox) are root's and are never touched.

Restore (also on the web page's "Deleted servers" card, #77): unpacks the final backup with the same checks as any
restore, refuses if a server with that name exists now or its game port is taken, and copies the backup schedule
back. The final backup stays in backups/deleted: Magrathea can't know whether it was copied anywhere else, so only
the operator removes it (step two). Start at boot is never turned back on; that stays root's.

Runs as the minecraft user, through the shim MCSuser puts on the PATH. No root needed:
stopping a server is allowed by the polkit rule, and everything deleted belongs to minecraft.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import tarfile
import time
from pathlib import Path

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
import mcsbackup as mb  # noqa: E402  the backup code: lock, stop, archive, list
import mcsfetch as mf   # noqa: E402  the data folder and the server name rule
import mcsrcon          # noqa: E402  who is allowed remote control (root-owned file, readable by minecraft)

HOME, INSTANCES = mf.HOME, mf.INSTANCES
DELETED = HOME / "backups" / "deleted"
STAMP = r"\d{8}-\d{6}"
# A folder in backups/deleted: <server name>-YYYYmmdd-HHMMSS, nothing else.
DELETED_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*-" + STAMP)
# systemctl is-enabled answers that mean the server starts by itself at boot.
AT_BOOT = {"enabled", "enabled-runtime", "linked", "linked-runtime", "alias"}


class Refused(Exception):
    """Something is not right; nothing was changed."""


def say(msg: str = "") -> None:
    print(msg, flush=True)


def size_of(p: Path) -> int:
    """Needs: a file or folder. Gives: its size in bytes, without following links."""
    if p.is_file():
        return p.lstat().st_size
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def mb_text(n: int) -> str:
    return f"{n / 2**20:.0f} MB" if n >= 2**20 else f"{n // 1024} KB"


def confirm(word: str) -> None:
    """Needs: the word the operator must type. Stops (Refused) on anything else, or with no keyboard."""
    try:
        typed = input(f"Type {word} to confirm, or press Enter to stop: ").strip()
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed != word:
        raise Refused("not confirmed")


### Step one: the server -----------------------------------------------------------------------
def server_folder(name: str) -> Path:
    """Needs: a server name. Gives: its folder, or Refused if the name is odd or not a real server.
    A link is refused: the folder must be a plain folder inside instance/."""
    if not mf.NAME_RE.match(name or ""):
        raise Refused(f"'{name}' is not a server name (letters, numbers, . _ - and no dot first)")
    d = INSTANCES / name
    if d.is_symlink() or not d.is_dir():
        raise Refused(f"there is no server called {name} in {INSTANCES}")
    return d


def root_blockers(name: str) -> list[str]:
    """Needs: a server name. Gives: the sudo commands the operator must run first (empty: none).
    These settings are root's, so this tool cannot undo them, and leaving them would hand them to
    any new server that reuses the name."""
    out = []
    boot = mb._sc("is-enabled", f"MCS@{name}.service").stdout.strip()
    if boot in AT_BOOT:
        out.append(f"sudo systemctl disable MCS@{name}      (it starts at boot)")
    remote = mcsrcon.load().get(name, [])
    for channel in remote:
        out.append(f"sudo MCSrcon disable {name} {channel}      (remote control is allowed)")
    return out


def delete_server(name: str) -> int:
    d = server_folder(name)
    blockers = root_blockers(name)
    if blockers:
        say(f"{name} has settings only root can change. Run these first, then MCSdelete {name} again:")
        for b in blockers:
            say(f"  {b}")
        return 1

    old = mb.list_backups(name)
    running = mb.is_up(mb.unit_state(name))
    say(f"This deletes the server {name}:")
    say(f"  its folder, {d} ({mb_text(size_of(d))}), with the world, mods and settings")
    if running:
        say("  it is RUNNING: players get the normal warning, then it stops")
    say(f"  its {len(old)} backup(s) ({mb_text(sum(b['size'] for b in old))}); one final backup is kept instead")
    say(f"The final backup goes in {DELETED}/. Delete that later with: MCSdelete backups")
    say("Logs and crash reports are not in backups, so they go for good.")
    if mb.offbox_status().get("configured"):
        say("Off-box copies are not touched. They are yours to remove (sudo MCSoffbox status shows where).")
    say()
    confirm(name)

    # From here to the end, no backup or restore can start (timer, web page or shell).
    with mb.exclusive():
        d = server_folder(name)  # again: it could have changed while we waited for the typing
        if mb.is_up(mb.unit_state(name)):
            mb.stop_server(name)  # raises if it won't stop: nothing deleted

        say("taking the final backup and checking it...")
        skipped: list = []
        final = mb.make_archive(name, "clean", skipped)
        if skipped:
            say(f"  not in the backup (links and other non-files): {', '.join(skipped)}")

        # Someone could have pressed Start in the web page during the backup.
        if mb.is_up(mb.unit_state(name)):
            raise Refused(f"{name} was started again during the backup. "
                          f"The new backup {final.name} is in {mb.BACKUPS}")

        # The final backup and the schedule go in their own folder, out of reach of pruning and of
        # any new server with this name. Then the server folder gets a hidden name: a hidden name is
        # not a server to any tool, so nothing can start or list it. If any of these three moves
        # fails, the ones already done are put back, so the server is as it was.
        when = time.time()
        while True:  # a name used before (the same server name deleted twice in one second) gets the next second
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when))
            keep = DELETED / f"{name}-{stamp}"
            if not keep.exists() and not (INSTANCES / f".deleting-{name}-{stamp}").exists():
                break
            when += 1
        gone = INSTANCES / f".deleting-{name}-{stamp}"
        settings = mb._path(name)
        undo = []  # (from, to) pairs that put a finished move back
        try:
            keep.mkdir(parents=True)
            os.rename(final, keep / final.name)
            undo.append((keep / final.name, final))
            with mb._state_lock():
                if settings.exists():
                    os.rename(settings, keep / "backup-settings.json")
                    undo.append((keep / "backup-settings.json", settings))
            os.rename(d, gone)
        except OSError as e:
            for src, dst in reversed(undo):
                os.rename(src, dst)
            with contextlib.suppress(OSError):
                keep.rmdir()
            raise Refused(f"could not move things into place ({e}). "
                          f"{name} is as it was but stopped, and the new backup {final.name} is in {mb.BACKUPS}") from None

        # Now the space comes back: the older backups and the server folder. Listed again here, inside
        # the lock, in case a scheduled backup ran while the operator was typing.
        for b in mb.list_backups(name):
            try:
                (mb.BACKUPS / b["name"]).unlink()
            except OSError as e:
                say(f"  could not delete the old backup {b['name']}: {e}")
        mb._sc("reset-failed", f"MCS@{name}.service", f"MCS@{name}.socket")
        try:
            shutil.rmtree(gone)
        except OSError as e:
            say(f"The server is deleted, but part of its folder was left at {gone}: {e}")
            say("It is hidden from every MCS tool. Delete it by hand once the problem is fixed.")
            return 1

    say(f"{name} is deleted. Its final backup is {keep / final.name}.")
    say(f"To get it back, unpack that into the servers folder before making a new {name}:")
    say(f"  sudo -u {mf.mcspaths.MCUSER} tar -xzf {keep / final.name} -C {INSTANCES}")
    say(f"To delete the final backup for good: MCSdelete backups {keep.name}")
    return 0


### Step two: what deleted servers left ------------------------------------------------------
def deleted_folders() -> list[Path]:
    """Gives: the folders in backups/deleted that look like ours, newest name last. No links."""
    if not DELETED.is_dir():
        return []
    return sorted(p for p in DELETED.iterdir()
                  if DELETED_RE.fullmatch(p.name) and p.is_dir() and not p.is_symlink())


def list_deleted() -> int:
    found = deleted_folders()
    if not found:
        say("No deleted servers have backups left.")
        return 0
    say(f"Backups of deleted servers, in {DELETED}:")
    for p in found:
        say(f"  {p.name}   {mb_text(size_of(p))}")
    say("Delete one for good with: MCSdelete backups <folder>")
    return 0


def delete_backups(folder: str) -> int:
    p = DELETED / folder
    if not DELETED_RE.fullmatch(folder or "") or p.is_symlink() or not p.is_dir():
        raise Refused(f"there is no folder called {folder} in {DELETED} (MCSdelete backups lists them)")
    say(f"This deletes, for good, the last backup of a deleted server: {p}")
    for f in sorted(p.iterdir()):
        say(f"  {f.name}   {mb_text(size_of(f))}")
    say("There is no undo. Off-box copies, if any, are not touched.")
    say()
    confirm(folder)
    shutil.rmtree(p)
    say(f"Deleted {folder}.")
    return 0


### Undo step one: put a deleted server back ---------------------------------------------------
def deleted_info(p: Path) -> dict:
    """Needs: a folder from deleted_folders(). Gives: its server name, when it was deleted (seconds, read from the
    folder name on this machine's clock), its size, and the final backup in it (None if there isn't exactly one)."""
    name, _, stamp = p.name.rpartition("-")
    name, _, day = name.rpartition("-")
    try:
        when = time.mktime(time.strptime(f"{day}-{stamp}", "%Y%m%d-%H%M%S"))
    except ValueError:
        when = None
    pat = mb.backup_re(name)
    archives = [f for f in p.iterdir() if f.is_file() and not f.is_symlink() and pat.fullmatch(f.name)] if mf.NAME_RE.match(name) else []
    return {"folder": p.name, "name": name, "deleted": when, "size": size_of(p),
            "archive": archives[0] if len(archives) == 1 else None, "exists": (INSTANCES / name).exists()}


def restore_deleted(folder: str) -> str:
    """Needs: a folder name in backups/deleted. Puts the server back under its old name and gives that name.
    Refused (nothing changed) if the folder isn't ours, a server with the name exists now, or its port is taken."""
    p = DELETED / (folder or "")
    if not DELETED_RE.fullmatch(folder or "") or p.is_symlink() or not p.is_dir():
        raise Refused(f"there is no folder called {folder} in {DELETED} (MCSdelete backups lists them)")
    info = deleted_info(p)
    name, archive = info["name"], info["archive"]
    if not mf.NAME_RE.match(name):
        raise Refused(f"{folder} does not hold a server name Magrathea can use")
    if archive is None:
        raise Refused(f"{folder} should hold exactly one final backup of {name}; it doesn't, so it was left alone")
    with mb.exclusive():  # no backup or restore runs meanwhile, here or anywhere
        d = INSTANCES / name
        if d.exists() or d.is_symlink():
            raise Refused(f"a server called {name} exists now. Delete or rename it first; nothing clever is tried")
        say(f"checking {archive.name}...")
        _, unpacked = mb._verify(name, archive)  # the normal restore's checks: only {name}/..., files and folders only
        if shutil.disk_usage(INSTANCES).free < unpacked:
            raise Refused(f"not enough disk space: it needs about {unpacked // 2**20} MB free")
        staging = mb._scratch("new", name, int(time.time()))
        try:
            staging.mkdir(parents=True)
            say("unpacking...")
            with tarfile.open(archive, "r:gz") as tf:
                mb._safe_extract(tf, staging)
            new = staging / name
            if not new.is_dir() or new.is_symlink():
                raise Refused("the final backup does not hold the server folder")
            port = mf.read_prop(new, "server-port", "25565")
            if port.isdigit():
                try:
                    mf.check_port(int(port), skip=name)
                except mf.McsError as e:
                    raise Refused(f"{e}. Change the other server's port first") from None
            if d.exists() or d.is_symlink():  # again, right before the move
                raise Refused(f"a server called {name} appeared meanwhile")
            os.rename(new, d)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        settings = p / "backup-settings.json"
        if settings.is_file() and not settings.is_symlink() and not mb._path(name).exists():
            with mb._state_lock():
                shutil.copyfile(settings, mb._path(name))  # a copy: the deleted folder stays as it was
    say(f"{name} is back. It is stopped; start it when you are ready. Start at boot is off.")
    say(f"Its final backup is still in {p}. Remove it when you no longer need it: MCSdelete backups {folder}")
    return name


### Command line --------------------------------------------------------------------------------
HELP = __doc__.split("\n\n")[1]


def main(argv: list[str]) -> int:
    if os.geteuid() == 0:
        # As root, the final backup and folders would be made root-owned and the minecraft user
        # (the web page, the timer) could no longer manage them. The MCSdelete command on the PATH
        # already runs this as minecraft.
        say("Run MCSdelete as yourself, not as root: it runs as the minecraft user by itself.")
        return 2
    # A server may be called "backups" too: MCSdelete --server backups.
    server = argv[1] if len(argv) == 2 and argv[0] == "--server" else None
    if len(argv) == 1 and argv[0] not in ("-h", "--help", "backups", "restore"):
        server = argv[0]
    try:
        if server is not None:
            return delete_server(server)
        if argv == ["backups"]:
            return list_deleted()
        if len(argv) == 2 and argv[0] == "backups":
            return delete_backups(argv[1])
        if len(argv) == 2 and argv[0] == "restore":
            try:
                restore_deleted(argv[1])
                return 0
            except (Refused, mb.BackupError) as e:
                say(f"Nothing was restored: {e}")
                return 1
        say(HELP)
        return 0 if argv in (["-h"], ["--help"]) else 2
    except Refused as e:
        say(f"Nothing was deleted: {e}.")
        return 1
    except mb.BackupError as e:
        # Busy, would not stop, backup failed: all before anything was deleted.
        say(f"Nothing was deleted: {e}")
        if server and mf.NAME_RE.match(server) and mb.unit_state(server) in ("inactive", "failed"):
            say(f"{server} is stopped. If it was running before, start it again with: systemctl start MCS@{server}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
