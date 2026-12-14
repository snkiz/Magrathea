#!/usr/bin/env python3
"""MCSproxy: put a game server behind a Velocity proxy on this computer, or take it back out (#50).

  MCSproxy link <server> <proxy>   the server listens only on 127.0.0.1 and takes its players from the proxy
  MCSproxy unlink <server>         put back what link changed
  MCSproxy list                    which servers are behind which proxy

Link works out every change first and writes nothing if a check fails. Then it writes, and prints each change:
  - the server's forwarding, with the proxy's secret (Paper/Folia: config/paper-global.yml, Fabric:
    config/FabricProxy-Lite.toml), owner-only, because the secret is what lets the proxy vouch for players;
  - server.properties: server-ip=127.0.0.1, online-mode=false, enable-status=true (the old values are kept in the
    server's mcs.json for unlink);
  - the proxy's forwarding.secret, made if the proxy has none yet (owner-only);
  - velocity.toml: player-info-forwarding-mode = "modern", the server in [servers], and in try if try is empty.

Each file is changed one line at a time, so comments and everything Magrathea doesn't know stay as they were.
Runs as the minecraft user (the command on the PATH does that), like MCSfetch. Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcsfetch as mf  # noqa: E402
import mcsrcon as mr  # noqa: E402  reads server.properties the way Java does; the online-mode gate
import mcsvelocity as velo  # noqa: E402  velocity.toml, one line at a time

BACKENDS = ("paper", "folia", "fabric")
HOST = "127.0.0.1"
# What a server behind the proxy needs in server.properties. enable-status stays on: ViaVersion on the proxy asks each
# server its version that way, and the 127.0.0.1 bind already keeps strangers from seeing it.
PROPS = {"server-ip": HOST, "online-mode": "false", "enable-status": "true"}
# A secret Magrathea will copy into other files: no spaces or quotes (it goes inside quotes in YAML and TOML).
SECRET_RE = re.compile(r"[A-Za-z0-9._~+/=-]{8,512}")
PAPER_KEYS = ("enabled", "online-mode", "secret")  # config/paper-global.yml, under proxies: velocity:
YAML_LINE = re.compile(r"( *)([A-Za-z0-9_.-]+):(?:\s+(.*?))?\s*$")


class Plan:
    """The files to write, in order, and what to tell the operator. Nothing is written until every check passed."""

    def __init__(self) -> None:
        self.writes: list[tuple[Path, str, int | None]] = []
        self.said: list[str] = []
        self.warned: list[str] = []

    def write(self, path: Path, text: str, mode: int | None = None, what: str = "") -> None:
        self.writes.append((path, text, mode))
        if what:
            self.said.append(what)

    def run(self) -> None:
        for path, text, mode in self.writes:
            mf.write_atomic(path, text, mode)
        for line in self.said:
            mf.say("  " + line)
        for line in self.warned:
            mf.warn(line)


def _read(base: Path, path: Path) -> str:
    """A file inside a server's folder, refusing links (a secret goes only where it seems to go)."""
    velo._no_links(base, path)
    return path.read_bytes().decode("utf-8")


def _yaml_keys(lines: list[str], path: tuple[str, ...]) -> dict[str, tuple[int, str]]:
    """The plain "key: value" lines directly inside one nested YAML block: {key: (line index, indent)}. Read the same
    way as mcsrcon's _yaml_block, which the start check uses."""
    found: dict[str, tuple[int, str]] = {}
    stack: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = YAML_LINE.match(line)
        if not m or line.lstrip().startswith("#"):
            continue
        lead, key, value = len(m.group(1)), m.group(2), (m.group(3) or "")
        while stack and stack[-1][0] >= lead:
            stack.pop()
        if not value or value.startswith("#"):
            stack.append((lead, key))
        elif tuple(k for _, k in stack) == path and key not in found:
            found[key] = (i, m.group(1))
    return found


def _paper_lines(server: str, text: str) -> tuple[list[str], dict[str, tuple[int, str]]]:
    lines = text.split("\n")
    at = _yaml_keys(lines, ("proxies", "velocity"))
    missing = [k for k in PAPER_KEYS if k not in at]
    if missing:
        raise mf.McsError(f"{server}'s config/paper-global.yml has no proxies: velocity: {', '.join(missing)} line; "
                          f"is it Paper's own file? Magrathea won't guess where to put it.")
    return lines, at


def _servers_dir(server: str) -> tuple[Path, dict]:
    d = mf.inst_dir(server)
    return d, mf.load_meta(d)


def _forwarding_file(d: Path, meta: dict) -> Path:
    return d / "config" / ("FabricProxy-Lite.toml" if meta.get("type") == "fabric" else "paper-global.yml")


def _secret(pd: Path, lines: list[str], plan: Plan) -> str:
    """The proxy's forwarding secret: read from the file velocity.toml names, or made now if there is none."""
    found = velo.top_value(lines, "forwarding-secret-file")
    name = velo._unquote(found[1].group(4)) if found and found[1].group(4).startswith('"') else None
    if not name or not velo.KEY_NAME_RE.fullmatch(name) or name in (".", ".."):
        raise mf.McsError("velocity.toml's forwarding-secret-file is not a plain file name in the proxy's folder; "
                          "Magrathea only uses a secret kept there")
    path = pd / name
    velo._no_links(pd, path)
    if path.exists():
        secret = _read(pd, path).strip()
        if not SECRET_RE.fullmatch(secret):
            raise mf.McsError(f"the proxy's {name} holds something Magrathea won't copy into other files (it must be "
                              f"8 or more letters, numbers or ._~+/=-, with no spaces or quotes)")
        return secret
    secret = secrets.token_urlsafe(24)
    plan.write(path, secret, 0o600, f"made the proxy's {name} (a new random secret, readable only by minecraft)")
    return secret


def link(server: str, proxy: str) -> int:
    sd, smeta = _servers_dir(server)
    pd, pmeta = _servers_dir(proxy)
    if not mf.is_proxy(pmeta):
        raise mf.McsError(f"{proxy} is not a Velocity proxy")
    if mf.is_proxy(smeta):
        raise mf.McsError(f"{server} is a proxy itself; link a game server to it")
    kind = smeta.get("type")
    if kind not in BACKENDS:
        raise mf.McsError(f"{server} is {kind or 'a server of unknown type'}. Only Paper, Folia and Fabric servers can "
                          f"take players from Velocity: vanilla has no forwarding, so every player would get an "
                          f"offline id and anyone could use any name")
    if smeta.get("proxy_link"):
        raise mf.McsError(f"{server} is already behind {smeta['proxy_link'].get('proxy')}: "
                          f"MCSproxy unlink {server} first")
    port = mf.game_port(sd)
    props = sd / "server.properties"
    if not port or not props.is_file():
        raise mf.McsError(f"{server} has no server.properties yet: start it once, stop it, then link")
    cfg = _forwarding_file(sd, smeta)
    if kind == "fabric" and not velo._has_file(sd, ("fabricproxy-lite",)):
        raise mf.McsError(f"{server} is a Fabric server without FabricProxy-Lite, which takes the players' real "
                          f"accounts from the proxy. Add it (it brings Fabric API too): MCSfetch add {server} "
                          f"fabricproxy-lite, then start the server once and stop it, and link again")
    if not cfg.is_file():
        raise mf.McsError(f"{server} has no {cfg.relative_to(sd)} yet. The server writes it on its first start: "
                          f"start it once, stop it, then link")
    plan = Plan()
    if kind == "fabric" and not velo._has_file(sd, ("fabric-api",)):
        plan.warned.append(f"{server} has no Fabric API that Magrathea can see; FabricProxy-Lite needs it")

    # The proxy: modern forwarding and its secret
    toml, end = velo._lines(pd)
    found = velo.top_value(toml, "player-info-forwarding-mode")
    mode = (velo._unquote(found[1].group(4)) or "").lower() if found and found[1].group(4).startswith('"') else None
    if mode not in ("none", "modern"):
        raise mf.McsError(f"the proxy's player-info-forwarding-mode is {mode or 'not one Magrathea can read'}. "
                          f"Magrathea links servers with modern forwarding only, and switching would cut off "
                          f"servers set up for the old one: change it in velocity.toml yourself if you mean to")
    secret = _secret(pd, toml, plan)
    online = velo.top_value(toml, "online-mode")
    if online and online[1].group(4) == "false":
        plan.warned.append("the proxy itself has online-mode = false, so nothing checks who players are, on any "
                           "server behind it. Turn it on in the proxy's Settings tab unless you mean it")

    # The server's own files
    text = _read(sd, props)
    now = mr.values(text)
    before = {k: now.get(k) for k in PROPS}
    new_props = mr.with_values(text, PROPS)
    plan.write(props, new_props, None, "server.properties: " + ", ".join(f"{k}={v}" for k, v in PROPS.items()))
    lines = _read(sd, cfg).split("\n")
    if kind == "fabric":
        found = velo.top_value(lines, "hackOnlineMode")
        kept = {"hackOnlineMode": lines[found[0]]} if found else {}
        velo.set_top(lines, "secret", velo._quote(secret), "FabricProxy-Lite.toml")
        velo.set_top(lines, "hackOnlineMode", "true", "FabricProxy-Lite.toml")
        what = "config/FabricProxy-Lite.toml: the proxy's secret, hackOnlineMode = true (readable only by minecraft)"
    else:
        lines, at = _paper_lines(server, "\n".join(lines))
        kept = {k: lines[at[k][0]] for k in PAPER_KEYS if k != "secret"}
        for k, v in (("enabled", "true"), ("online-mode", "true"), ("secret", f"'{secret}'")):
            lines[at[k][0]] = f"{at[k][1]}{k}: {v}"
        what = "config/paper-global.yml: proxies → velocity enabled, online-mode true, the proxy's secret " \
               "(readable only by minecraft)"
    plan.write(cfg, "\n".join(lines), 0o600, what)

    # velocity.toml: [servers], try, forwarding mode
    listed = velo.servers_in(toml)
    if velo.only_examples(listed):
        for n in velo.EXAMPLE_SERVERS:
            velo.drop_entry(toml, "servers", n)
        for h in velo.EXAMPLE_HOSTS:
            velo.drop_entry(toml, "forced-hosts", h)
        velo.set_try(toml, [])
        plan.said.append("velocity.toml: took out Velocity's example servers (lobby, factions, minigames) and their "
                         "example.com forced hosts")
        listed = velo.servers_in(toml)
    address = f"{HOST}:{port}"
    same = [n for n, a in listed["servers"].items() if velo._local_port(a) == port]
    if same:
        name, added = same[0], False
        plan.said.append(f"velocity.toml already lists {server} as {name} ({listed['servers'][name]})")
    elif server in listed["servers"]:
        raise mf.McsError(f"velocity.toml already has a server called {server}, at {listed['servers'][server]}. "
                          f"Rename or remove that one in velocity.toml first")
    else:
        name, added = server, True
        velo.put_server(toml, name, address)
        plan.said.append(f"velocity.toml [servers]: {name} = \"{address}\"")
    tried = not listed["try"]
    if tried:
        velo.set_try(toml, [name])
        plan.said.append(f"velocity.toml try = [\"{name}\"]: players land on {name} when they join")
    if mode != "modern":
        velo.set_top(toml, "player-info-forwarding-mode", '"modern"')
        plan.said.append('velocity.toml: player-info-forwarding-mode = "modern"')
    plan.write(velo._path(pd), end.join(toml) + end)

    smeta["proxy_link"] = {"proxy": proxy, "name": name, "address": address, "added": added, "tried": tried,
                           "properties": before, "forwarding": kept}
    mf.say(f"Linking {server} to {proxy}:")
    plan.run()
    mf.save_meta(sd, smeta)
    why = mr.open_offline(mr.values(new_props), sd)
    if why:  # should not happen; the start check would switch online-mode back on
        mf.warn(f"the start check still finds a problem: {why}")
    mf.say(f"Restart both to use it: MCSstop {server}; MCSstart {server}; MCSstop {proxy}; MCSstart {proxy}.\n"
           f"Players now join through {proxy}. On the router, forward only the proxy's port, never {server}'s.")
    return 0


def _without(text: str, keys: set[str]) -> str:
    """server.properties with these keys taken out (every spelling of them)."""
    out = [raw for key, _, raw in mr._entries(text) if key not in keys]
    return "\n".join(out) + "\n"


def unlink(server: str) -> int:
    sd, smeta = _servers_dir(server)
    link_ = smeta.get("proxy_link")
    if not isinstance(link_, dict):
        raise mf.McsError(f"{server} was not linked to a proxy with MCSproxy, so there is nothing to put back")
    plan = Plan()
    proxy, name = str(link_.get("proxy", "")), str(link_.get("name", ""))

    # The proxy first: refuse before anything is written if forced-hosts still sends players here
    pd = mf.INSTANCES / proxy
    if mf.NAME_RE.match(proxy) and (pd / mf.VELOCITY_TOML).is_file():
        toml, end = velo._lines(pd)
        listed = velo.servers_in(toml)
        hosts = [h for h, names in listed["forced"].items() if name in names]
        if hosts:
            raise mf.McsError(f"velocity.toml's forced-hosts sends {', '.join(hosts)} to {name}. Velocity won't start "
                              f"with a forced host pointing at a server it doesn't have: change those first")
        if listed["servers"].get(name) == link_.get("address"):
            velo.drop_entry(toml, "servers", name)
            plan.said.append(f"velocity.toml [servers]: took out {name}")
        elif name in listed["servers"]:
            plan.warned.append(f"velocity.toml's {name} now points at {listed['servers'][name]}, not this server; "
                               f"left it as it is")
        if name in listed["try"]:
            rest = [n for n in listed["try"] if n != name]
            velo.set_try(toml, rest)
            plan.said.append(f"velocity.toml try: took out {name}")
            if not rest:
                plan.warned.append(f"{proxy}'s try list is empty now, so players have nowhere to land when they join. "
                                   f"Link another server, or add one to try in velocity.toml")
        plan.write(velo._path(pd), end.join(toml) + end)
    else:
        plan.warned.append(f"the proxy {proxy} is gone or has no velocity.toml; nothing to change there")

    # The server's files: forwarding off, then server.properties as it was
    cfg = _forwarding_file(sd, smeta)
    kept = link_.get("forwarding") or {}
    if cfg.is_file():
        lines = _read(sd, cfg).split("\n")
        if smeta.get("type") == "fabric":
            velo.set_top(lines, "secret", '""', "FabricProxy-Lite.toml")
            found = velo.top_value(lines, "hackOnlineMode")
            if found and kept.get("hackOnlineMode"):
                lines[found[0]] = kept["hackOnlineMode"]
            plan.warned.append(f"FabricProxy-Lite is still on {server}, and (unchecked) it may turn away players "
                               f"who don't come through a proxy. To let players join it directly: "
                               f"MCSfetch remove {server} fabricproxy-lite")
        else:
            lines, at = _paper_lines(server, "\n".join(lines))
            for k in PAPER_KEYS:  # the lines as they were; the secret is never kept, so it goes back to empty
                i, lead = at[k]
                lines[i] = f"{lead}secret: ''" if k == "secret" else kept.get(k, lines[i])
        plan.write(cfg, "\n".join(lines), None, f"{cfg.relative_to(sd)}: forwarding off, the proxy's secret taken out")
    props = sd / "server.properties"
    if props.is_file():
        text = _read(sd, props)
        before = link_.get("properties") or {}
        text = _without(text, {k for k, v in before.items() if v is None})
        text = mr.with_values(text, {k: v for k, v in before.items() if v is not None})
        plan.write(props, text, None, "server.properties: " +
                   ", ".join(f"{k}={v}" if v is not None else f"{k} taken out" for k, v in before.items()))
    smeta.pop("proxy_link")
    mf.say(f"Taking {server} out from behind {proxy}:")
    plan.run()
    mf.save_meta(sd, smeta)
    mf.say(f"Restart both to use it. {server} checks players itself again (online-mode), and listens where it did "
           f"before. The proxy's secret is left as it is: other servers may use it.")
    return 0


def cmd_list() -> int:
    rows = []
    for d in sorted(mf.INSTANCES.iterdir()) if mf.INSTANCES.is_dir() else []:
        if d.is_dir() and mf.NAME_RE.match(d.name):
            try:
                ln = mf.load_meta(d).get("proxy_link")
            except mf.McsError:
                continue
            if isinstance(ln, dict):
                rows.append(f"{d.name} is behind {ln.get('proxy')} (as {ln.get('name')}, {ln.get('address')})")
    mf.say("\n".join(rows) if rows else "No server is linked to a proxy with MCSproxy.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="MCSproxy", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("link", help="put a server behind a Velocity proxy on this computer")
    s.add_argument("server")
    s.add_argument("proxy")
    s = sub.add_parser("unlink", help="put back what link changed")
    s.add_argument("server")
    sub.add_parser("list", help="which servers are behind which proxy")
    a = p.parse_args(argv)
    try:
        if a.cmd == "link":
            return link(a.server, a.proxy)
        if a.cmd == "unlink":
            return unlink(a.server)
        return cmd_list()
    except (mf.McsError, OSError, UnicodeDecodeError) as e:
        print(f"MCSproxy: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
