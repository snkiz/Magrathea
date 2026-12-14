# Installing Magrathea

Magrathea runs Minecraft servers as system services on Linux, and manages what they run the way a package
manager does: server jars, mods and settings. It is not a launcher. It starts each server with the same `java`
command you would type yourself, and everything it writes is Minecraft's own files in Minecraft's own layout, so a
server works the same with or without Magrathea. If hosting from a launcher is where most people start, Magrathea
is the next step: a little more to learn, and a server the operating system looks after properly.

This page covers installing it, the web page, your first server and backups.

**Recommended for a home server:** an Ubuntu LTS release.

**Tested on:** Ubuntu 26.04 under WSL2, Python 3.14, systemd 259. Other Debian/Ubuntu versions should
work but have not been tried. A physical machine (Debian) is the next thing to test.

## What you need

- A Linux machine with **systemd** and a normal user who can use **sudo**.
- Internet access (Minecraft downloads, Mojang name lookups, Modrinth/CurseForge).
- These packages (Debian/Ubuntu names):

  ```
  sudo apt install python3 sudo polkitd acl openjdk-25-jre-headless
  ```

  - `polkitd`: without it the web page cannot start or stop servers. A desktop system (Wayland or X11)
    already has it, along with `pkexec`; Magrathea only needs the daemon, not `pkexec`. The installer notices
    when it is missing and says so.
  - `acl`: optional, keeps new files in the right group automatically.
  - **Java**: which one you need depends on the Minecraft version.

    | Minecraft | Java | Package |
    | --- | --- | --- |
    | 26.1 and newer | 25 | `openjdk-25-jre-headless` |
    | 1.20.5 to 1.21.x | 21 | `openjdk-21-jre-headless` |
    | 1.18 to 1.20.4 | 17 | `openjdk-17-jre-headless` |

    Versions before 1.18 need something older. Install the Java a version needs before you download its
    server jar; Magrathea then points the server at it, and lists the ones it finds in `/usr/lib/jvm` on the
    server's Settings tab. Not every Debian or Ubuntu release packages every Java. If `apt` cannot find
    one, use another source such as Adoptium.
- Python 3 only, nothing from pip. (Developed and tested with 3.14; older versions are untested.)

## Install

There are two ways in. They put everything in the same folders, so your servers don't care which you used.

- **The .deb package** (Debian and Ubuntu): apt installs it, updates it and removes it, like any other package.
- **The installer script** (`MCSuser`, from the zip or a git clone): any Linux with systemd.

Packages: the .deb on the GitHub release page is built by this project, and SHA256SUMS lets you check it. A package in
a distribution's own archive (Debian, Ubuntu universe and so on), kept by a maintainer who answers for it and passes
bugs on to us, is fine too. Other copies, such as one person's upload to a user repository, haven't been checked by
anyone here. Use them at your own risk.

### From the .deb

Download `magrathea_<version>_all.deb` from the release page, then:

```
sudo apt install ./magrathea_<version>_all.deb
```

The `./` matters: it tells apt this is a file, not a package name to look up. apt pulls in Python, sudo and acl,
and by default polkit and a Java too. The package sets up the same things the script does (below) and adds you to
the `minecraft` group. **Log out and back in** so that takes effect.

Updating: install the newer .deb the same way. Running servers keep going and use the new version at their next
restart. Removing: see [Uninstalling](#uninstalling).

Already have a script install? Remove it first with `MCSuninstall` (not `--purge`): your servers, backups, login
keys and the `minecraft` user stay, and the package picks them up. The package refuses to install over a script
install, because the script's copies of the systemd units would quietly win over the package's.

### With the installer script

1. Put the Magrathea folder on the machine (clone it, or unzip a release download) and go into it:

   ```
   cd Magrathea          # a release zip unpacks to a folder named after the release, e.g. magrathea-0.10
   ```

2. Run the installer **as your normal user** (it asks for sudo itself; do not run it as root):

   ```
   ./MCSuser
   ```

   It creates a `minecraft` system user, installs the Magrathea program in `/opt/magrathea` (owned by root) and
   creates `/opt/minecraft` (owned by `minecraft`) for your servers and backups. It installs the systemd
   units, the polkit rule and the `MCS...` commands, turns on the backup timer, and adds you to the
   `minecraft` group. Read it first if you like; it is commented. It is safe to run again: it
   replaces the program and leaves your servers and backups alone.

   It ends by checking that the permissions Magrathea relies on behave as expected, and says if something is
   worth a look. It only reports: it never changes anyone else's rules, and it is not a security audit.
   To check again later: `sudo bash /opt/magrathea/lib/MCS/mcscheck.sh`

3. **Log out and back in** so your new group membership takes effect.

## Start the web page

```
sudo systemctl enable --now MCSweb
sudo MCSkey add <your name>
```

`MCSkey` prints a key **once**. Only a hash is kept, and only root can make or revoke keys
(`sudo MCSkey list`, `sudo MCSkey revoke <name>`, `sudo MCSkey audit`). Make one per person.

Open <http://localhost:8080> and paste the key. The page listens on `127.0.0.1` only. To reach it from
another computer, use an SSH tunnel, for example:

```
ssh -L 8080:127.0.0.1:8080 you@the-server
```

then open <http://127.0.0.1:8080> on your own machine (through a tunnel, `localhost` can fail where `127.0.0.1`
works). Do not put it on the internet as it is: there is no HTTPS yet.

## Your first server

1. **+ New server**: a name, your Minecraft name (you become the first whitelisted player and an operator),
   a port (each server needs its own), optionally a world seed, and accept the Minecraft EULA.
2. **Mods & jar** tab: pick *vanilla*, *paper* or *fabric* and a version, then **Download**.
3. Press **Start**. The first start takes a while (it downloads and builds the world).
4. Friends join with `server-address:port` once their names are on the whitelist (**Settings** tab, *Players*).
   The whitelist is on by default.

## Backups (on by default)

Every server is backed up at 04:00 each day: players are warned, the server stops, is copied and
checked, and starts again. The newest 7 daily and 4 weekly backups are kept. Change all of this on
the **Backups** tab, where you can also **Test** a backup (unpacks it into a scratch folder and checks it,
without touching the server) or **Restore** one (your current state is saved first so you can undo).

Backups on the same disk are not enough: if the disk dies they die with it. Keep a separate copy:

```
sudo MCSoffbox set /path/to/folder/on/another/drive
```

It copies new backups there every hour and never deletes anything. It refuses a folder the
`minecraft` user could change, and a folder on the same disk as the servers (add `--same-disk-ok`
for a trial). `sudo MCSoffbox status` shows how it is going; the page shows a notice until it is set up.

## Deleting a server

`MCSdelete <server>` deletes a server. It shows what will go and asks you to type the server's name. Then it
stops the server, takes one final backup and checks it, and deletes the server folder and its older backups to
free the space. If the final backup fails, nothing is deleted. The web page has no delete button on purpose.

The final backup is kept in `/opt/minecraft/backups/deleted/<server>-<date>-<time>/`, out of reach of the backup
schedule, so a new server with the same name starts with no backups. `MCSdelete backups` lists those, and
`MCSdelete backups <folder>` deletes one for good (again, you type its name). Off-box copies are never touched.

A server that starts at boot or has remote control allowed must have those switched off first
(`sudo systemctl disable MCS@<server>`, `sudo MCSrcon disable <server>`); MCSdelete says which.

## Commands

`MCShelp` lists everything. The ones you will use: `MCScreate`, `MCSfetch` (jars and mods), `MCSproxy`,
`MCSbackup`, `MCSconf`, `MCSbrowse`, `MCSstart`, `MCSstop`, `MCSdelete`, `MCSkey`, `MCSoffbox`.
Servers are ordinary systemd units:

```
systemctl status MCS@<server>
journalctl -u MCS@<server> -f      # the console
MCSstart <server>                  # the web page's Start button; it says which systemctl command it runs
```

## Helpers over SSH

A helper is someone you trust to look after the servers from their own login. Add them to the `minecraft` group
(they need to log out and back in once):

```
sudo usermod -aG minecraft <their login>
```

They can then run `MCScreate`, `MCSimport`, `MCSconf`, `MCSfetch`, `MCSproxy`, `MCSbackup`, `MCSstart` and
`MCSstop`.
sudo asks for their own password, and the commands run as the `minecraft` user, never as root. `sudo -l` shows
them the list. The rule is `/etc/sudoers.d/magrathea`, written by MCSuser.

A helper is not the `minecraft` user: they sign in as themselves, with an ordinary account of their own. What they
run through the MCS commands runs as `minecraft`, so they have the same reach as a mod. They can't reach root, other
people's files, the login keys or the off-box copy, but anything they add (a jar, a config) runs or is read as
`minecraft`.
`MCSconf` opens files in nano's restricted mode for them, which can save only that file and can't run commands.

Left out on purpose, so they stay with you: `MCSdelete`, and the root tools (`MCSkey`, `MCSrcon`, `MCSoffbox`, and
the key part of `MCScred`). A helper reads the console in the web page, with a login key of their own: reading it
with `journalctl` needs more than the `minecraft` group gives.

What a helper can reach: everything the `minecraft` user can, which is everything a mod can. They can change or
delete any server's files and the on-box backups, and start and stop servers. That is why the off-box copy
(`MCSoffbox`) matters. Take someone out of the group to remove them: `sudo gpasswd -d <their login> minecraft`.

## Where things are

| Path | What |
| --- | --- |
| `/opt/magrathea` | the Magrathea program: commands, web page, tools (owned by root; nothing the `minecraft` user runs can change it) |
| `/opt/minecraft/instance/<server>` | each server's files |
| `/opt/minecraft/backups/instance` | the backups |
| `/opt/minecraft/.config/MCS` | Magrathea's settings |
| `/etc/opt/magrathea` | login keys and the off-box settings (root-owned) |
| `/usr/local/bin` | the `MCS...` commands (`/usr/bin` with the .deb: packages may not use `/usr/local`) |

These are the defaults. Before 0.10 the program was in `/opt/mcs` and the settings in `/etc/MCS`; updating moves
them (see [Updating](#updating)). The servers stay in `/opt/minecraft` on purpose: that folder is Minecraft's own
program and files, laid out the way Mojang ships them, and you need it somewhere easy to find. Every Magrathea tool reads its folders from one file, `lib/MCS/paths.conf` in the program
folder, which records where this install put things.

### Installing somewhere else (for packagers)

**Most people should skip this.** The defaults above are what Magrathea is tested with, and there is no reason to
change them unless you are building a package for a distribution or know exactly why you need other folders.
A wrong choice here can leave the program somewhere the `minecraft` user can write, which undoes the protection
described under "Who can do what".

Give MCSuser the folders you want. Leave out any you are happy with:

```
./MCSuser --prefix /usr/lib/magrathea --home /srv/minecraft --conf /etc/magrathea --bin /usr/bin
```

| Option | Default | What goes there |
| --- | --- | --- |
| `--prefix` | `/opt/magrathea` | the Magrathea program |
| `--home` | `/opt/minecraft` | your servers, backups and settings |
| `--conf` | `/etc/opt/magrathea` | login keys and other root-only settings |
| `--bin` | `/usr/local/bin` | the `MCS...` commands |

Folders must be full paths made of letters, numbers, `.`, `_`, `-` and `/`. Nothing may go inside `/home` or `/root`
(every Magrathea service's sandbox hides them), and the program folder not inside `/srv`, `/var` or `/media` either. The
data folder may go in `/srv` or `/var/lib`, the usual places for a service's data: the servers' sandbox then shows the
game an empty `/srv` (or `/var`) with only that server's own folder in it. MCSuser writes your choice into the installed
`paths.conf` and into the systemd units. Editing that file by hand afterwards does not move anything. The user stays
`minecraft`: the systemd units and the polkit rule name it.

Run MCSuser with the same options every time you update. Running it with other `--prefix`, `--conf` or `--bin` folders
moves the program, settings and commands there (the same way an update from 0.9 does). `--home` is never moved:
MCSuser stops and says so rather than leave your servers behind.

## Who can do what (so you know what to trust)

- Only root can make or revoke login keys and set up the off-box copy.
- Everyone with a key has the same access in the web page. There are no helper roles.
- A helper over SSH (in the `minecraft` group) can run the everyday MCS commands as `minecraft`, never as root.
- Mods and plugins run as the `minecraft` user, and so does the web page. Anything they can read or
  delete on this machine, a mod can too, including the on-box backups. That is
  the reason for the separate copy, and for only installing mods you trust.
- The Magrathea program in `/opt/magrathea` is owned by root. A mod, a helper in the `minecraft` group or the web page
  can read and run it but cannot change it, so a mod cannot rewrite the web page's code or the key tool.

## Updating

Pull the new files and run `./MCSuser` again (with the same options, if you chose your own folders). It replaces
`/opt/magrathea`; servers and backups are left alone. If the web page is running it is restarted so it uses the new
version, which stops any job running in it (a download, for example) and signs everyone out; Minecraft servers keep
running. With the .deb, install the newer package instead.

**Updating from 0.9 or older** moves two folders: the program from `/opt/mcs` to `/opt/magrathea`, and the settings
(login keys and all) from `/etc/MCS` to `/etc/opt/magrathea`. MCSuser says what it will move before it starts.
Running servers are stopped cleanly first (players get the usual warning and the world is saved), because their
units run the program from the old folder, and started again at the end. Your own changes to Magrathea's units
(`systemctl edit`, for a web port say) are pointed at the new folders, and each one changed is listed. Servers and
backups are not moved. If both settings folders exist with something in them, it stops and asks you to choose:
it won't mix two sets of login keys.

## Uninstalling

With the .deb, use apt (below). Otherwise run `./MCSuninstall` from the download, or `/opt/magrathea/MCSuninstall` if
you deleted the download. Like MCSuser, run
it as your normal user; it asks for sudo itself. Start with a dry run, which lists everything and changes nothing:

```
./MCSuninstall --dry-run
```

There are two ways to remove Magrathea:

- `./MCSuninstall` removes the program, the systemd units (and any changes you made to them with
  `systemctl edit`), the polkit rule, the PATH setting and the MCS commands. It **keeps** your servers, worlds and
  backups in `/opt/minecraft`, your settings and login keys in `/etc/opt/magrathea`, and the `minecraft` user that
  owns them.
  Running `./MCSuser` again later picks up where you left off. You type `uninstall` to confirm.
- `./MCSuninstall --purge` also **deletes** `/opt/minecraft`, `/etc/opt/magrathea` and the `minecraft` user and group. First
  it offers a final, checked backup of each server into a `magrathea-final-<date>` folder in your own home folder,
  owned by you, with a README.txt that says how to unpack each one and run it without Magrathea. Only the servers as
  they are now are saved, not the older backups; copy `/opt/minecraft/backups` first if you want those. You type the
  data folder's path (`/opt/minecraft`) to confirm.

Why plain mode keeps the `minecraft` user: your kept files are owned by it. If the user is deleted, the files belong
to a bare number, and the next system user created on the machine can get that number, and your worlds with it.

Both stop every server first, with no countdown for players, so warn them in game. If something still runs as
`minecraft` afterwards (a shell you left open, say), or a final backup fails, nothing is removed. Once removing
starts there is no undo, but if it stops halfway, running it again finishes the job. The off-box copy's folder
(MCSoffbox) is never touched.

If you installed into your own folders, MCSuninstall reads them from the installed `paths.conf`. Running the copy
inside the program folder finds them by itself; from the download, add `--prefix <your program folder>`.

### The .deb

- `sudo apt remove magrathea` stops every server cleanly first (the usual warning, then the world is saved), then
  removes the program, units and commands. It **keeps** your servers, backups, login keys and settings, the
  `minecraft` user, and what starts at boot, so installing the package again (or running MCSuser) picks up where you
  left off. Installing the package again also starts the servers that were running when you removed it.
- `sudo apt purge magrathea` also clears what the package set up: what starts at boot, your changes to its units, the
  sudo rule and the PATH setting. It still **keeps** your servers, backups, login keys and the `minecraft` user: a
  package can't know whether you want them. It ends by listing them and how to delete them by hand.

MCSuninstall refuses to remove a package install, so apt's records stay right.

## Known rough edges

- Light mode is a placeholder; dark mode is the designed one.
- CurseForge search and downloads are not available yet. Modrinth works; for a CurseForge-only mod,
  download it from their site and upload the jar on the Files tab.
- Not done yet: NeoForge/Forge, HTTPS and internet-facing setup, a one-click "new world with this seed".
