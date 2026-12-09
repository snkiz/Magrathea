# Tests

These scripts check Magrathea on a real machine. They are **not** unit tests and they are **not safe on a
machine you care about.**

**Run them only on a throwaway Linux machine with systemd** (a VM, or a disposable WSL distro), as root.
They create and delete the real `minecraft` user, `/opt/minecraft`, the systemd units and test servers.
`install/full.sh teardown` removes the `minecraft` user and everything under `/opt/minecraft`, **including
worlds and backups**. Never run any of them where you have servers you want to keep.

They run on any disposable systemd machine, not only WSL. (They used to start with `wsl-`; that was historical.)

## Groups

The scripts are in folders by what they test and what they need:

- `safe/`: needs only Python or a throwaway folder. Safe to run anywhere.
- `install/`: installing, reinstalling and checking the install. `install/full.sh` also makes and removes the
  `smoke` server that the other groups use.
- `server/`: making, starting, stopping and breaking game servers.
- `web/`: the web page and its API.
- `backup/`: backups, restore and the off-box copy.
- `keys/`: the key broker.
- `play/`: **by hand only.** A real person's Minecraft name is looked up, whitelisted and made an operator, then
  that person joins with a real game client. `run.sh` never runs it. The name comes from `MAGRATHEA_TEST_PLAYER`,
  a `PLAYER=yourname` line in `tests/local.conf` (git ignores that file), or a question. Never put it in a script.
  The other groups use public stand-in names (Notch, jeb_) and need no account.

The scripts take Magrathea's folders from `mcs/lib/MCS/paths.conf` (through `lib.sh`), so they follow the defaults.
To test the packager options, set any of `MAGRATHEA_TEST_PREFIX`, `MAGRATHEA_TEST_HOME`, `MAGRATHEA_TEST_CONF` or
`MAGRATHEA_TEST_BIN` when you start them, e.g. `sudo SUDO_USER=$USER MAGRATHEA_TEST_PREFIX=/usr/lib/magrathea bash
tests/run.sh all`. The installs in the tests then pass the matching options to MCSuser.

To test the .deb instead of MCSuser, build it (`bash packaging/build.sh`, see the top of that file for nFPM) and set
`MAGRATHEA_TEST_DEB` to it: `sudo SUDO_USER=$USER MAGRATHEA_TEST_DEB=dist/magrathea_<version>_all.deb bash
tests/run.sh all`. The installs then use apt, the package's folders come from `packaging/deb-paths.conf`, and
teardown tests `apt remove` and `apt purge` (`install/deb-remove.sh`) instead of MCSuninstall. On GitHub, tick
"Test the .deb package" when starting the hosted run.

`lib.sh` holds the helpers the scripts share (PASS and FAIL lines, the count at the end, running as `minecraft`,
calling the web API). It is loaded by the scripts, not run on its own.

## Running them

`run.sh` runs a group, or everything in order, and lists the scripts that failed at the end:

```
bash tests/run.sh safe                                  # the safe group: no root, touches nothing
sudo SUDO_USER=$USER bash tests/run.sh setup            # install Magrathea, make and fill the 'smoke' server
sudo SUDO_USER=$USER bash tests/run.sh server           # one group: install, server, web, backup or keys
sudo SUDO_USER=$USER bash tests/run.sh teardown         # test MCSuninstall, which removes everything again
sudo SUDO_USER=$USER bash tests/run.sh all              # all of the above, in order
```

## By hand, one script at a time

Any script can also run on its own. A known-good order for the main ones:

```
sudo SUDO_USER=$USER bash tests/install/full.sh install       # install Magrathea the normal way
sudo SUDO_USER=$USER bash tests/install/full.sh create        # make the 'smoke' server
sudo SUDO_USER=$USER bash tests/install/full.sh fetch         # download a Fabric server and one mod
bash tests/web/web.sh                                         # the web API (as a user in the minecraft group)
sudo bash tests/backup/backup.sh                              # backups, restore, retention, interruption
sudo bash tests/backup/offbox.sh                              # the separate copy
sudo bash tests/web/modcheck.sh                               # the mod pre-check
sudo bash tests/server/remote.sh                              # RCON and the management server stay off unless allowed
sudo bash tests/server/helpers.sh                             # helpers in the minecraft group: MCS commands yes, root no
sudo bash tests/server/delete.sh                              # MCSdelete, on a copy of smoke
sudo bash tests/keys/cred.sh                                  # the key broker (removes any key set with MCScred)
sudo bash tests/server/init.sh                                # the server jar completes server.properties
sudo bash tests/server/velocity.sh                            # a Velocity proxy: made, downloaded, started, stopped
sudo bash tests/install/install-check.sh                      # the install check spots bad rules (plants, then removes)
sudo SUDO_USER=$USER bash tests/install/reinstall-links.sh    # running MCSuser again does not follow planted links
sudo SUDO_USER=$USER bash tests/install/migrate.sh            # moving the program and settings folders (0.9 -> now)
sudo SUDO_USER=$USER bash tests/install/full.sh teardown      # remove everything again
```

`backup/offbox-disk.sh` makes a small loop-mounted disk to test the separate copy on a real second device.
The scripts in `safe/` need only Python (and `fetch-smoke.sh` a network connection) and are safe to run anywhere:
`python3 -I tests/safe/remote-control.py`.

The scripts print `PASS` and `FAIL` lines and end with `passed: N  failed: N`; read the `FAIL` lines first.
The checks that run inside Python are in the count too, and a Python crash counts as a failure.
`install/full.sh` and `server/failures.sh` print what they see for you to read, without a count.

## Status

- Written for the current layout, a single `minecraft`-owned `/opt/minecraft`. When the program and data
  trees are split, the paths in these scripts will need updating.
- Cleaning these up and running them automatically is [issue #45](https://github.com/snkiz/Magrathea/issues/45).
- Not run automatically. There is no CI for them yet: a normal CI runner is not a disposable systemd
  machine with a real `minecraft` user.
- Not yet run on real hardware (a physical USB drive, a network share), on Debian, or in a browser.
