#!/bin/bash
# mcssetup.sh: set up this machine for Magrathea: the minecraft user, the data and settings folders and their
# permissions, the CurseForge key, the backup timer and the key broker.
#
#   sudo bash <program folder>/lib/MCS/mcssetup.sh [your login]
#
# MCSuser runs it after copying the program into place, and so does the .deb's install script, so there is one
# place that knows how a machine is set up. Safe to run again: servers and backups are not touched, and file
# permissions on the data folder are reset (which fixes permission problems).
# The folders come from the installed paths.conf next to this script. With a login, that person is added to
# the minecraft group.
set -u
lib="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
pconf="$lib/paths.conf"
[[ $(id -u) -eq 0 ]] || { echo "mcssetup.sh: run this as root." >&2; exit 1; }
get () {  # get <NAME>: the value of NAME= in the installed paths.conf (the last one wins)
  sed -n "s/^$1=//p" "$pconf" | tail -n 1
}
prefix="$(get PREFIX)"; mchome="$(get MCS_HOME)"; confdir="$(get CONF_DIR)"; mcuser="$(get MCUSER)"
owner="${1:-}"
[[ "$mcuser" == minecraft && -n "$mchome" && -n "$confdir" ]] ||
  { echo "mcssetup.sh: $pconf is missing a folder, or MCUSER is not minecraft." >&2; exit 1; }

#############################################################################
### The minecraft user, and the top of the data folder
echo -e "\nchecking for ${mcuser} user..."
if ! id -u "$mcuser" >/dev/null 2>&1; then
  echo "User ${mcuser} does not exist. Creating..."
  useradd -r -m -U -d "$mchome" -s /bin/bash "$mcuser" || exit 1
else
  echo "${mcuser} user found."
fi
mkdir -p "$mchome"   # only the top folder: /opt is root's. The folders inside are made further down.

#############################################################################
### Settings: keys, the CurseForge key, root-only settings
# The keys live in $confdir, readable by the $mcuser group but writable only by root: the web service can check
# a key but not make or revoke one, and neither can a mod or anyone who is only in the $mcuser group.
mkdir -p "$(dirname "$confdir")"   # /etc/opt on most systems; a plain mkdir leaves an existing one as it is
install -d -m 750 -o root -g "$mcuser" "$confdir"
install -d -m 700 -o root -g root "$confdir/cred"
# The project's CurseForge key goes here, root only. Updating replaces it.
if [[ -f "$prefix/curseforge-project" ]]; then
  install -m 600 -o root -g root "$prefix/curseforge-project" "$confdir/cred/curseforge-project"
fi
[[ -f "$confdir/keys.json" ]] && chown root:"$mcuser" "$confdir/keys.json" && chmod 640 "$confdir/keys.json"
[[ -f "$confdir/remote.json" ]] && chown root:"$mcuser" "$confdir/remote.json" && chmod 640 "$confdir/remote.json"

#############################################################################
### Services that are on from the start
if [[ -d /run/systemd/system ]]; then
  systemctl daemon-reload
  # Scheduled backups are on by default: a world is real work. Each server's time can be changed in the web
  # page or with MCSbackup schedule. They only warn, stop and copy a server when its time comes.
  systemctl enable --now MCSbackup.timer >/dev/null 2>&1 ||
    echo "NOTE: could not enable the backup timer; run: sudo systemctl enable --now MCSbackup.timer"
  # The key broker: it makes the CurseForge requests. Only root can read the keys.
  systemctl enable --now MCScred.socket >/dev/null 2>&1 ||
    echo "NOTE: could not start the key broker; run: sudo systemctl enable --now MCScred.socket"
else
  echo "NOTE: systemd is not running here, so the backup timer and key broker were not switched on."
fi

#############################################################################
### Java and acl: not needed to install, but say so now
if ! compgen -G "/usr/lib/jvm/*/bin/java" >/dev/null && ! command -v java >/dev/null; then
  echo "NOTE: no Java found, so a server will not start yet."
  echo "      Minecraft 26.1 and newer needs Java 25; 1.20.5 to 1.21.x needs Java 21."
  echo "      Debian/Ubuntu: sudo apt install openjdk-25-jre-headless   (or openjdk-21-jre-headless)"
  echo "      Not every release packages every Java. INSTALL.md lists the older versions."
fi
if ! command -v setfacl >/dev/null; then
  echo "NOTE: acl is not installed. Everything works, but new files may need their group fixed;"
  echo "      running MCSuser again resets that. Install it with: sudo apt install acl"
fi

#############################################################################
### Permissions on the data folder (the program folder stays root-owned)
echo -e "\nSetting ${mcuser} folder permissions${owner:+ and adding $owner to the $mcuser group}."
chown -hR "$mcuser:$mcuser" "$mchome"
# Everything else inside runs as $mcuser, not root. A mod can swap a folder here for a link while this runs,
# and root would follow it to anywhere on the machine; $mcuser can only change its own.
# From /, because $mcuser may not be able to look into the folder this was started in.
as_mc () { (cd / && runuser -u "$mcuser" -- "$@"); }
as_mc mkdir -p "$mchome"/{instance,import/mods,import/config,backups/mods,backups/PlayerData,backups/instance,.config/MCS}
as_mc chmod -R g+rwX,o-rwx "$mchome"
as_mc find "$mchome" -type d -exec chmod g+s {} +
if command -v setfacl >/dev/null; then
  as_mc setfacl -Rdm u::rwX,g:"$mcuser":rwX,o::- "$mchome"
fi
if [[ -n "$owner" && "$owner" != root ]] && id -u "$owner" >/dev/null 2>&1; then
  usermod -aG "$mcuser" "$owner"
fi

#############################################################################
### Servers that started at boot before an uninstall
# MCSuninstall (kept data) switches them off and writes them down here. They are listed, not switched back on:
# the new program may need a look first, and that is the operator's call. Said once, then the note goes.
before="$confdir/at-boot-before-uninstall"
if [[ -f "$before" && ! -L "$before" ]]; then
  mapfile -t was < <(grep -E '^MCS@[A-Za-z0-9_][A-Za-z0-9._-]*\.service$' "$before")
  off=()
  for u in "${was[@]}"; do
    systemctl is-enabled --quiet "$u" 2>/dev/null || off+=("$u")
  done
  if [[ ${#off[@]} -gt 0 ]]; then
    echo -e "\nThese servers started at boot before Magrathea was uninstalled. They don't now:"
    printf '  %s\n' "${off[@]}"
    echo "Switch one back on when you're ready: sudo systemctl enable ${off[0]}   (or AutoStart on its web page)"
  fi
  rm -f "$before"
fi

#############################################################################
### Running services pick up the new program
if [[ -d /run/systemd/system ]]; then
  # The broker starts again by itself on the next request, with the new program.
  systemctl try-restart MCScred.service 2>/dev/null || true
  # A web interface that is already running still has the old program loaded, so restart it.
  # try-restart does nothing if it is not running. Minecraft servers are not touched.
  if systemctl is-active --quiet MCSweb; then
    echo "Restarting the web interface so it runs the new version (a job running in it is stopped)."
    systemctl try-restart MCSweb || echo "NOTE: the restart failed; run: sudo systemctl restart MCSweb"
  fi
fi
exit 0
