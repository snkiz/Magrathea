#!/bin/bash
# mcsmigrate.sh: move an older install's program and settings folders to where this release keeps them.
# Sourced, not run, by MCSuser and by the .deb's install script, both as root. Sourcing it does nothing by
# itself; the caller runs the steps in this order:
#
#   migrate_find     work out where an older install is, if there is one, and what has to move
#   migrate_check    stop before anything changes if a move can't be done safely
#   migrate_stop     stop Magrathea's services (and the servers, cleanly, if the program moves)
#   migrate_conf     move the settings folder (login keys, remote control, off-box settings, keys for sites)
#     ... the caller installs the new program and its systemd units here ...
#   migrate_finish   point your unit changes at the new folders, remove the old program and old commands,
#                    and start again what was running
#
# Each step does nothing when nothing has to move, so it runs on every install and update.
# Not a one-off: when a default folder changes again, add the old one to moves.conf and this code handles it.
#
# Servers and backups (MCS_HOME) are never moved here. That is people's worlds.
#
# Needs these set before migrate_find: new_prefix new_confdir new_bindir mchome, and mig_lib (the folder
# holding moves.conf). Sets: old_prefix old_confdir old_bindir (empty when there is nothing to move).
# shellcheck disable=SC2154  # those are set by the caller, so shellcheck cannot see them here

#############################################################################
### Small helpers

mig_path_ok () {  # mig_path_ok <value>: a full path of plain characters, not /, no . or .. parts (MCSuser's rule)
  [[ "$1" =~ ^/[A-Za-z0-9._-][A-Za-z0-9._/-]*$ && "$1/" != */../* && "$1/" != */./* && "$1" == /*/* ]]
}

mig_root_dir () {  # mig_root_dir <folder>: a real folder (not a link) owned by root, two levels deep or more
  mig_path_ok "$1" && [[ -d "$1" && ! -L "$1" && "$(stat -c %u "$1")" == 0 ]]
}

mig_trusted_conf () {  # mig_trusted_conf <paths.conf>: there, a plain file, owned by root. One anyone else
  # could have written is not believed.
  [[ -f "$1" && ! -L "$1" && "$(stat -c %u "$1")" == 0 ]]
}

mig_get () {  # mig_get <paths.conf> <NAME>: the value of NAME= in it (the last one wins)
  sed -n "s/^$2=//p" "$1" | tail -n 1
}

mig_moves () {  # mig_moves <NAME>: the old folders moves.conf lists for NAME, one per line
  [[ -f "$mig_lib/moves.conf" ]] || return 0
  awk -v n="$1" '$1 == n && $2 ~ /^\// {print $2}' "$mig_lib/moves.conf"
}

mig_program () {  # mig_program <folder>: does it look like a Magrathea program folder MCSuser made?
  mig_root_dir "$1" && [[ -d "$1/bin" ]] && mig_trusted_conf "$1/lib/MCS/paths.conf"
}

mig_sed_path () {  # mig_sed_path <folder>: the folder with its dots escaped, for a sed pattern
  printf '%s' "$1" | sed 's/[.]/\\./g'
}

#############################################################################
### The steps

migrate_find () {  # Where is an older install, and does anything have to move? Changes nothing.
  old_prefix=""; old_confdir=""; old_bindir=""; mig_old_home=""
  local c pconf="" cands=() d
  # Program folders an older install could be in: the one /etc/profile.d/mcs.sh names (MCSuser writes it,
  # and so does the .deb), then the old defaults in moves.conf. The new folder itself is not a move.
  if [[ -f /etc/profile.d/mcs.sh ]]; then
    # The line looks like:  case ":$PATH:" in *:/opt/mcs/bin:*) ;; ...
    cands+=("$(sed -n 's|.*\*:\(/[^*]*\)/bin:\*).*|\1|p' /etc/profile.d/mcs.sh | head -n 1)")
  fi
  mapfile -t -O "${#cands[@]}" cands < <(mig_moves PREFIX)
  for c in "${cands[@]}"; do
    [[ -n "$c" && "$c" != "$new_prefix" ]] || continue
    if mig_program "$c"; then pconf="$c/lib/MCS/paths.conf"; break; fi
  done
  if [[ -n "$pconf" ]]; then
    old_prefix="$(mig_get "$pconf" PREFIX)"
    old_confdir="$(mig_get "$pconf" CONF_DIR)"
    old_bindir="$(mig_get "$pconf" BIN_DIR)"
    mig_old_home="$(mig_get "$pconf" MCS_HOME)"
    # The folder it was found in must be the one it says it is, like MCSuninstall checks.
    [[ "$old_prefix" == "${pconf%/lib/MCS/paths.conf}" ]] || old_prefix="${pconf%/lib/MCS/paths.conf}"
    mig_path_ok "$old_confdir" || old_confdir=""
    mig_path_ok "$old_bindir" || old_bindir=""
  elif mig_trusted_conf "$new_prefix/lib/MCS/paths.conf"; then
    # An install already in the new program folder: its settings folder may still be somewhere else
    # (for example, it was installed with --conf, and this run leaves that option out).
    old_confdir="$(mig_get "$new_prefix/lib/MCS/paths.conf" CONF_DIR)"
    mig_path_ok "$old_confdir" || old_confdir=""
    mig_old_home="$(mig_get "$new_prefix/lib/MCS/paths.conf" MCS_HOME)"
  fi
  # No settings folder found that way: look for one left in an old default place (or in today's default, when
  # this install was given another). This is the usual case after MCSuninstall: it removes the program, so its
  # paths.conf, but keeps the settings.
  if [[ -z "$old_confdir" || ! -d "$old_confdir" ]]; then
    old_confdir=""
    while read -r d; do
      [[ "$d" != "$new_confdir" ]] && mig_root_dir "$d" && { old_confdir="$d"; break; }
    done < <(mig_moves CONF_DIR; mig_get "$mig_lib/paths.conf" CONF_DIR)
  fi
  [[ "$old_confdir" == "$new_confdir" || ! -d "$old_confdir" ]] && old_confdir=""
  [[ "$old_bindir" == "$new_bindir" ]] && old_bindir=""
  return 0
}

migrate_check () {  # Stops (exit 1) before anything changes if a move can't be done safely.
  if [[ -n "${mig_old_home:-}" && "$mig_old_home" != "$mchome" ]]; then
    echo "Your servers and backups are in $mig_old_home, but this install would use $mchome." >&2
    echo "Magrathea never moves servers. Run it again with: --home $mig_old_home   Nothing was changed." >&2
    exit 1
  fi
  if [[ -n "$old_prefix" ]] && ! mig_program "$old_prefix"; then
    echo "$old_prefix does not look like a Magrathea program folder, so it will not be moved. Nothing was changed." >&2
    exit 1
  fi
  if [[ -n "$old_confdir" ]]; then
    if ! mig_root_dir "$old_confdir"; then
      echo "$old_confdir is not a plain root-owned folder, so it will not be moved. Nothing was changed." >&2
      exit 1
    fi
    if [[ -e "$new_confdir" ]] && [[ ! -d "$new_confdir" || -L "$new_confdir" || -n "$(ls -A "$new_confdir")" ]]; then
      echo "Magrathea's settings are in $old_confdir, and $new_confdir is already there with something in it." >&2
      echo "Magrathea will not mix the two (they hold login keys). Look at both, keep the one you want in" >&2
      echo "$new_confdir and delete the other, then run this again. Nothing was changed." >&2
      exit 1
    fi
  fi
  [[ -n "$old_prefix" ]] || return 0
  # Things that must not be cut off halfway when the servers stop for the move.
  if systemctl list-units --plain --no-legend --state=active,activating 'MCSinit@*' 2>/dev/null | grep -q .; then
    echo "A new world is being made right now. Run this again when it is done. Nothing was changed." >&2
    exit 1
  fi
  local lock="$mchome/.config/MCS/backup/.lock"
  if [[ -f "$lock" ]] && id -u minecraft >/dev/null 2>&1 &&
     ! (cd / && runuser -u minecraft -- flock -n "$lock" true); then
    echo "A backup or restore is running right now. Run this again when it is done. Nothing was changed." >&2
    exit 1
  fi
  return 0
}

migrate_say () {  # Says what will move. Call after migrate_check, before migrate_stop.
  [[ -n "$old_prefix$old_confdir" ]] || return 0
  echo
  echo "Magrathea keeps its files in new folders from this release on, so this install moves them:"
  [[ -n "$old_prefix" ]] && echo "  program   $old_prefix -> $new_prefix (the old folder is removed)"
  [[ -n "$old_confdir" ]] &&
    echo "  settings  $old_confdir -> $new_confdir (login keys and root's settings, moved as they are)"
  [[ -n "$old_bindir" ]] && echo "  commands  $old_bindir -> $new_bindir"
  echo "  Your servers and backups stay where they are, in $mchome."
  if [[ -n "$old_prefix" ]]; then
    echo "  Running servers are stopped cleanly first (players get the usual warning and the world is saved),"
    echo "  then started again at the end."
  fi
  if [[ -n "$old_prefix" && "$old_prefix" != "$(mig_get "$mig_lib/paths.conf" PREFIX)" ]] &&
     ! mig_moves PREFIX | grep -qxF "$old_prefix"; then
    echo "  NOTE: $old_prefix is a folder you chose, not an old default. If you meant to keep it, press Ctrl+C now"
    echo "        and run this again with the same options you installed with."
    sleep 5
  fi
}

migrate_stop () {  # Stops what would be cut off by the move, and remembers it so migrate_finish can start it again.
  mig_was_on=(); mig_servers=()
  [[ -n "$old_prefix$old_confdir" && -d /run/systemd/system ]] || return 0   # nothing to move, or no systemd running
  local u
  for u in MCSweb.service MCSbackup.timer MCSoffbox.timer MCScred.socket; do
    systemctl is-active --quiet "$u" 2>/dev/null && mig_was_on+=("$u")
  done
  systemctl stop MCSbackup.timer MCSoffbox.timer MCSweb.service MCScred.socket MCScred.service 2>/dev/null
  # The servers only need stopping when the program moves: their units run it from the old folder, and their
  # stop command (which saves the world) must still be there when they stop.
  [[ -n "$old_prefix" ]] || return 0
  mapfile -t mig_servers < <(systemctl list-units --plain --no-legend --state=active,activating,reloading \
    'MCS@*.service' 2>/dev/null | awk '{print $1}')
  if [[ ${#mig_servers[@]} -gt 0 ]]; then
    echo "stopping ${#mig_servers[@]} server(s) cleanly for the move: ${mig_servers[*]}"
    echo "(each warns its players and saves its world; this can take a couple of minutes)"
    systemctl stop "${mig_servers[@]}" ||
      echo "NOTE: a server did not stop cleanly; systemctl status <its unit> may say why." >&2
  fi
}

migrate_conf () {  # Moves the settings folder, whole, with its owners and modes as they are.
  [[ -n "$old_confdir" ]] || return 0
  echo "moving the settings: $old_confdir -> $new_confdir"
  mkdir -p "$(dirname "$new_confdir")"
  [[ -d "$new_confdir" ]] && rmdir "$new_confdir"   # migrate_check made sure it is empty
  mv -T "$old_confdir" "$new_confdir" ||
    { echo "Could not move $old_confdir to $new_confdir. Nothing else was changed." >&2; exit 1; }
}

migrate_finish () {  # After the new program and units are in place: tidy up the old folders, start things again.
  local f u pat
  # Your changes to Magrathea's units ('systemctl edit', for a web port say) can name the old folders.
  # They are yours, so they are only edited where they name an old folder, and each one is listed.
  for f in /etc/systemd/system/MCS*.d/*.conf; do
    [[ -f "$f" && ! -L "$f" ]] || continue
    for pat in "$old_prefix" "$old_confdir"; do
      [[ -n "$pat" ]] || continue
      if grep -qF "$pat/" "$f"; then
        [[ "$pat" == "$old_prefix" ]] && u="$new_prefix" || u="$new_confdir"
        sed -i "s|$(mig_sed_path "$pat")/|$u/|g" "$f"
        echo "updated your unit change $f: $pat -> $u"
      fi
    done
  done
  [[ -n "$old_prefix$old_confdir" && -d /run/systemd/system ]] && systemctl daemon-reload
  # The old program folder, now nothing points at it. Checked again: only a folder MCSuser made goes.
  if [[ -n "$old_prefix" ]] && mig_program "$old_prefix"; then
    rm -rf --one-file-system "$old_prefix" && echo "removed the old program folder $old_prefix"
  fi
  # Old commands, when the command folder changed: only files MCSuser wrote (they carry its line).
  if [[ -n "$old_bindir" && -d "$old_bindir" ]]; then
    for f in "$old_bindir"/MCS*; do
      [[ -f "$f" && ! -L "$f" ]] && grep -q '^# Added by MCSuser' "$f" && rm -f "$f"
    done
  fi
  # Start again what was running before the move.
  [[ ${#mig_was_on[@]} -gt 0 ]] && systemctl start "${mig_was_on[@]}" 2>/dev/null
  for u in "${mig_servers[@]}"; do
    echo "starting $u again..."
    systemctl start --no-block "$u" || echo "NOTE: could not start $u; try: sudo systemctl start $u" >&2
  done
  return 0
}
