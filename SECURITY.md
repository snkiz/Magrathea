# Security

Magrathea serves a web page that can start, stop, back up and change Minecraft servers, so it was reviewed
on purpose. This is a short summary of what was checked, what held up, what is still open, and what
you should know before you use it.

**How it was reviewed.** The owner's own software was tested on throwaway machines (Ubuntu 26.04 under
WSL2) with an AI assistant (Claude) doing the testing under the owner's direction: first as a black box
from outside the web page, then logged in, then as a low-privilege SSH user on the machine, and last by
following `INSTALL.md` on a clean install. It is **not** an independent third-party audit. If you find
something it missed, please tell us (see the end).

## What Magrathea is built to defend

Some things are powerful on purpose, and the review treated them that way:

- **Everyone with a login key has the same access in the web page.** There are no helper roles. Make one
  key per person and revoke it when they leave.
- **Mods and plugins run as the `minecraft` user, and so does the web page.** Anything a mod can reach, a
  keyholder can reach, and the other way round. Only install mods you trust.
- **Backups are the safety net.** The goal is that damage can be undone, not that it cannot happen.
  Because a mod can delete the backups on the same machine, Magrathea has a separate, root-owned copy tool
  (`MCSoffbox`) that never deletes. **It only protects you once you set it up**, and it is opt-in.
- **The page listens on `127.0.0.1` only, with no HTTPS yet.** Reach it from another computer through an
  SSH tunnel. Do not put it on the internet as it is.

The line the review defended: a keyholder, a bad mod or a helper must not reach root, other users on the
machine, or the off-box copy, and the owner must keep a trustworthy record and working key revocation.
That line held in the first review, except as F-6 and F-7, found later, describe.

## What held up

- **Login:** keys are 192-bit random secrets and only a hash is stored; no user lookup is possible;
  ten wrong keys lock the source out for ten minutes (behind the socket address, so a forged
  `X-Forwarded-For` does nothing); sessions are opaque random values, ended on the server when a key is
  revoked.
- **The web server:** a strict content-security policy, no inline scripts, host-header checks against
  DNS rebinding, a custom header against cross-site requests, a one-megabyte body limit (see F-8), and clean
  handling of malformed or oversized input (no request smuggling).
- **The API:** names, paths, uploads and settings are validated; every `../` and encoded variant stayed
  inside its folder; service settings cannot inject into a systemd unit; mod uploads check the jar's
  contents, not only its name.
- **The machine:** the web page and the servers run as `minecraft` under systemd confinement
  (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`); the one polkit rule lets them
  only start, stop, restart and reset the failed state of Magrathea's own server units (see F-6). A
  low-privilege SSH user in the `minecraft` group has no sudo and no path to root.
- **The program is root-owned:** Magrathea is installed in `/opt/magrathea`, separate from your servers and backups in
  `/opt/minecraft`. The `minecraft` user, and so any mod, can read and run the program but cannot create,
  edit or rename anything in it, which was tested directly. A mod cannot rewrite the web page's code.
- **Root tools:** `MCSkey` and `MCSoffbox` run from that root-owned folder and never run anything a
  lower-privileged user can write. `MCSoffbox` opens files without following links, checks what it wrote, and refuses a
  destination the `minecraft` user can write.
- **The record:** every change made through the web page is written to the journal by root, under the
  key's name, and a helper or a mod cannot forge or erase it (`sudo MCSkey audit`).

## Findings and where they stand

No critical or high findings. One medium (F-6), two low to medium (F-7, F-8), one design finding (F-1), a few low ones.

| | Severity | What | Status |
|---|---|---|---|
| F-1 | Low to medium | RCON, a plaintext side channel to the server console, could be switched on from the web page, with its password readable there, and it survives a revoked key. | Fixed: RCON, and Minecraft's newer management server, are switched off at every server start unless the operator has allowed them for that server with `sudo MCSrcon enable`, which shows a plain warning first. The web page can neither set nor read them. |
| F-2 | Low | A very deeply nested request dropped the connection with no answer. | Fixed: a normal 400. |
| F-3 | Low | A setting sent as the wrong type gave a 500. | Fixed: a 400. |
| F-4 | Low | Possible secrets in the audit record. | Not reproduced: the record keeps only the console command text or the action name, never request bodies. A test guards it. A secret typed into the console would be recorded, on purpose. |
| F-5 | Low | The session cookie has no `Secure` flag. | Open: harmless over localhost HTTP; it will be set when HTTPS support lands. |
| F-6 | Medium | The polkit rule did not check which operation was asked for, so `minecraft`, and so any mod, could also `set-property`, `kill` and `bind` on server units. `bind` mounts a host folder into a running server, which got past locked parent folders and the unit's own blocked paths. No root access. | Fixed: the rule allows only start, stop, restart and reset-failed. Run `MCSuser` again to get it. A test guards it, and the install check looks for it. |
| F-7 | Low to medium | The installer set permissions inside the data folder as root. A mod that swapped a folder there for a link, timed against an install or update, could have root change something elsewhere on the machine, such as setting the set-group-ID bit on a root program; a link planted beforehand made root create folders outside. | Fixed: those steps run as `minecraft`. A test covers a link planted beforehand; the timed swap has no automated test. |
| F-8 | Low to medium | The web page did not check `Content-Length` properly. With `-1`, anyone who could connect, without logging in, got past the one-megabyte limit and had it hold whatever they sent in memory. A logged-in upload with a length of 0 saved an empty file, and other bad values gave a 500 or a dropped connection. | Fixed: digits only, checked before anything is read, and empty uploads are refused. A test covers it. |
| F-9 | Low | A backup name that fits the naming pattern but is no real date (month 13, say) stopped the pruning of old backups with an error. Anyone who can write the backups folder, a mod included, could make one and so stall the clean-up until the disk filled. Found in 0.9. | Fixed in 0.10: such a name no longer breaks the list or the pruning. The security checklist asks about it, and a test covers it. |
| I-1 | Info | `NaN` and `Infinity` were accepted as JSON. | Fixed. |
| I-2 | Info | A few ignored settings return success quietly. | Open, cosmetic. |
| D-1 | Doc | The installer did not warn about missing Java or `acl`. | Fixed. |

Two early suspicions were wrong and were withdrawn after they were checked with a second tool: a
supposed missing body-size limit, and a supposedly missing polkit rule.

## Known limits you should plan around

- **Remote control, once you allow it, is outside the web page's protections.** If you turn on RCON or the
  management server for a server (`sudo MCSrcon enable`), it uses its own shared password or secret: it is not
  tied to a login key, it keeps working after a key is revoked, and what is sent through it is not in the audit
  record. RCON sends its password and every command unencrypted. The management server uses TLS (encrypted)
  unless `management-server-tls-enabled` is false; its keystore is set up by hand. Never open either port to
  the internet. A mod is a program and
  can open its own ports; Magrathea cannot stop that.

- **Off-box backups are opt-in.** Until `sudo MCSoffbox set <folder on another drive>` is done, a bad mod or
  a helper can delete the only copies. The page shows a notice until it is set up.
- **Everyone with a key can do a lot.** Keys are personal, but access is not tiered.
- **No HTTPS.** Do not expose the page to the internet without something in front of it that provides it.
- **Not yet tested on real hardware:** a physical USB drive, a network share, and a Debian machine.

## Reporting a problem

Please report security problems through this repository's **Security** tab ("Report a vulnerability") so
they are private until fixed, not as a public issue. Tell us what you did, what you expected and what
happened. We cannot promise a time, but we will answer.

## How we disclose

- Details of a security problem are published once a release that fixes it is available, not before.
- The release notes say that the release fixes a security problem and that you should update.
- Then this file, and a GitHub security advisory where it is worth one, say what was affected, which version
  fixes it and what to do.
- If you reported it, we will credit you unless you would rather we didn't.

This is a spare-time project, so we do not promise dates.
