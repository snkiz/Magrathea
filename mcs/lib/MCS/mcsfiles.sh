#!/bin/bash
# mcsfiles.sh: write the files that tie Magrathea into the system: the systemd units, the polkit rule, the
# helpers' sudo rule, the PATH setting for the minecraft user and the MCS commands on everyone's PATH.
#
#   bash mcsfiles.sh <source mcs folder> <paths.conf> <root>
#
# One script for both ways of installing, so the two can't drift apart:
#   MCSuser runs it with root / and writes the files straight into the system.
#   packaging/build.sh runs it with root = an empty build folder, and the files go into the .deb.
# The folders come from the paths.conf given (the one the install will have), never from this file.
# Run as root when writing into the system. It never touches servers, backups or settings.
set -u
src="$1"; pconf="$2"; root="${3%/}"

#############################################################################
### Folders, from the paths.conf given
get () {  # get <NAME>: the value of NAME= in that paths.conf (the last one wins)
  sed -n "s/^$1=//p" "$pconf" | tail -n 1
}
prefix="$(get PREFIX)"; mchome="$(get MCS_HOME)"; confdir="$(get CONF_DIR)"; bindir="$(get BIN_DIR)"
mcuser="$(get MCUSER)"; unitdir="$(get UNIT_DIR)"; polkitdir="$(get POLKIT_DIR)"; by="$(get INSTALLED_BY)"
for v in "$prefix" "$mchome" "$confdir" "$bindir" "$unitdir" "$polkitdir"; do
  # The same rule as MCSuser: these go into unit files and scripts through sed, so plain characters only.
  [[ "$v" =~ ^/[A-Za-z0-9._-][A-Za-z0-9._/-]*$ && "$v/" != */../* && "$v/" != */./* ]] ||
    { echo "mcsfiles.sh: $pconf has a folder that is not usable: '$v'" >&2; exit 1; }
done
[[ "$mcuser" == minecraft ]] || { echo "mcsfiles.sh: MCUSER must be minecraft for now." >&2; exit 1; }
# Every file written here carries this line, so MCSuninstall (or a person) can tell whose it is.
if [[ "$by" == deb ]]; then
  mark="# Part of the magrathea package: apt remove magrathea removes it."
else
  mark="# Added by MCSuser"
fi
# mkdir, not install -d: an existing system folder keeps its own owner and mode (/etc/sudoers.d is 750).
mkdir -p "$root$unitdir" "$root$bindir" "$root/etc/profile.d"

#############################################################################
### The systemd units, with the install's folders filled in
# The servers' sandbox hides /srv, /var and /media. With the data folder inside one of them (say
# /srv/minecraft), a server instead gets an empty, read-only /srv with only its own folder put back into it.
in_hidden () {  # in_hidden <folder> <hidden...>: prints the hidden folder <folder> is inside, if any
  local d="$1" h; shift
  for h in "$@"; do [[ "$d" == "$h" || "$d" == "$h"/* ]] && { echo "$h"; return 0; }; done
  return 1
}
datahide="$(in_hidden "$mchome" /srv /var /media || true)"
render () {  # render <file> <destination>: the templates are written for the default folders
  local t; t="$(mktemp)"
  # Each default is swapped for a marker first, so a chosen folder that happens to contain another default
  # (say /opt/magrathea-data) is not changed a second time. /etc/opt/magrathea goes first: it contains
  # /opt/magrathea.
  sed -e "s|/etc/opt/magrathea|@CONF@|g" -e "s|/opt/magrathea|@PREFIX@|g" -e "s|/opt/minecraft|@HOME@|g" \
      -e "s|@PREFIX@|$prefix|g" -e "s|@HOME@|$mchome|g" -e "s|@CONF@|$confdir|g" "$1" > "$t"
  if [[ -n "$datahide" ]] && grep -q '^InaccessiblePaths=' "$t" && grep -q '^ReadWritePaths=.*/instance/%i$' "$t"; then
    sed -i -E -e "/^InaccessiblePaths=/ s# -?$datahide( |\$)#\1#" \
      -e "/^InaccessiblePaths=/ a TemporaryFileSystem=$datahide:ro\nBindPaths=$mchome/instance/%i" "$t"
  fi
  install -m 644 "$t" "$2"; rm -f "$t"
}
for u in MCS@.service MCS@.socket MCSinit@.service MCScred.socket MCScred.service MCSweb.service \
         MCSbackup.service MCSbackup.timer MCSoffbox.service MCSoffbox.timer; do
  render "$src/lib/systemd/$u" "$root$unitdir/$u"
done

#############################################################################
### The polkit rule: lets the minecraft user start and stop MCS servers (and nothing else)
# Written beside it, then renamed into place: polkit reloads whenever its folder changes and must never read a
# half-written rule. A name not ending in .rules is ignored by polkit.
if [[ -n "$root" || -d "$polkitdir" ]]; then
  mkdir -p "$root$polkitdir"
  install -m 644 "$src/lib/systemd/MCS.rules" "$root$polkitdir/.50-mcs.tmp" &&
    mv -f "$root$polkitdir/.50-mcs.tmp" "$root$polkitdir/50-mcs.rules"
else
  echo "NOTE: polkit is not installed, so the web interface cannot start/stop servers."
  echo "      Install it (Debian/Ubuntu: sudo apt install polkitd) and run MCSuser again."
  echo "      (pkexec, the command-line part, is not needed here; desktop systems already have it.)"
fi

#############################################################################
### The helpers' sudo rule
# Anyone in the $mcuser group may run the everyday MCS commands as $mcuser, never as root. sudo asks for their own
# password. Each command is named by its full path in the root-owned program folder, so nobody in the group can
# swap in another script. MCSdelete, MCSweb, MCSkey, MCSrcon, MCSoffbox and MCScred are left out on purpose:
# those stay with the operator.
helper_cmds=(MCScreate MCSimport MCSconf MCSfetch MCSproxy MCSbackup MCSstart MCSstop)
visudo="$(command -v visudo || ls /usr/sbin/visudo 2>/dev/null)"
if [[ -n "$root" && -z "$visudo" ]]; then
  echo "mcsfiles.sh: building a package needs visudo (Debian/Ubuntu: the sudo package) to check the sudo rule." >&2
  exit 1
fi
if [[ -n "$root" || -d /etc/sudoers.d ]] && [[ -n "$visudo" ]]; then
  mkdir -p "$root/etc/sudoers.d"
  t="$(mktemp)"
  {
    echo "$mark"
    echo "# People in the $mcuser group may run these MCS commands as $mcuser, never as root."
    printf '%%%s ALL=(%s) ' "$mcuser" "$mcuser"
    printf '%s, ' "${helper_cmds[@]/#/$prefix/bin/}" | sed 's/, $//'
    echo
  } > "$t"
  # visudo checks it first: a broken file in sudoers.d can stop sudo working for everyone. The name with a dot
  # in it is ignored by sudo, so the rule only takes effect when it is renamed into place, whole.
  if "$visudo" -cqf "$t"; then
    install -m 440 "$t" "$root/etc/sudoers.d/.magrathea.tmp" &&
      mv -f "$root/etc/sudoers.d/.magrathea.tmp" "$root/etc/sudoers.d/magrathea"
  else
    echo "NOTE: the helpers' sudo rule did not pass visudo's check, so it was not installed. Please report this."
    [[ -n "$root" ]] && exit 1   # a package must not be built without it
  fi
  rm -f "$t"
else
  echo "NOTE: sudo (with /etc/sudoers.d) is not installed, so helpers in the $mcuser group cannot run the MCS commands."
fi

#############################################################################
### Commands on the PATH
# The minecraft user gets the program's bin folder. Everyone else gets small root-owned shims that run each
# tool AS minecraft through sudo, not the scripts themselves: you must never run something minecraft can edit
# as yourself.
cat > "$root/etc/profile.d/mcs.sh" <<PROFILE
$mark
# The MCS tools for the $mcuser user.
if [ "\$(id -un 2>/dev/null)" = "$mcuser" ]; then
  case ":\$PATH:" in *:$prefix/bin:*) ;; *) PATH="\$PATH:$prefix/bin" ;; esac
fi
PROFILE
chmod 644 "$root/etc/profile.d/mcs.sh"

shim () {  # shim <name> <what it does> <command line>: one small command on the PATH
  printf '#!/bin/sh\n%s\n# %s\n%s\n' "$mark" "$2" "$3" > "$root$bindir/$1"
  chmod 755 "$root$bindir/$1"
}
# The root tools run straight from the root-owned program folder (they ask for sudo themselves when they need it).
shim MCSkey    "Runs the root-owned MCSkey tool (asks for sudo itself)." \
  "exec python3 -I $prefix/lib/MCS/mcskey.py \"\$@\""
shim MCScred   "Runs the root-owned MCScred tool (asks for sudo itself when it needs it)." \
  "exec python3 -I -B $prefix/lib/MCS/mcscred.py \"\$@\""
shim MCSrcon   "Runs the root-owned MCSrcon tool (asks for sudo itself)." \
  "exec python3 -I $prefix/lib/MCS/mcsrcon.py \"\$@\""
shim MCSoffbox "Runs the root-owned MCSoffbox tool (asks for sudo itself)." \
  "exec python3 -I $prefix/lib/MCS/mcsoffbox.py \"\$@\""
for t in MCSimport MCScreate MCSconf MCSfetch MCSproxy MCSweb MCSbackup MCSdelete MCSstart MCSstop; do
  shim "$t" "Runs the MCS tool as the $mcuser user." "exec sudo -u $mcuser -H $prefix/bin/$t \"\$@\""
done
# These two only look, so they run as whoever typed them, with no sudo. MCSbrowse opens the folder in your own
# file manager: being in the $mcuser group (and the folder's ACLs) is what lets you in.
for t in MCSbrowse MCShelp; do
  shim "$t" "Runs the root-owned MCS tool as you." "exec $prefix/bin/$t \"\$@\""
done
exit 0
