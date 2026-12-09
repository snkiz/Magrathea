<h1 align="center">🌍 Magrathea</h1>

<p align="center"><b>Minecraft servers as systemd services on Linux, managed like packages.</b></p>

<p align="center">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/github/license/snkiz/Magrathea"></a>
  <a href="https://github.com/snkiz/Magrathea/actions/workflows/lint.yml"><img alt="Lint" src="https://github.com/snkiz/Magrathea/actions/workflows/lint.yml/badge.svg"></a>
  <a href="https://github.com/snkiz/Magrathea/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/snkiz/Magrathea?include_prereleases"></a>
  <img alt="Platform: Linux + systemd" src="https://img.shields.io/badge/platform-Linux%20%2B%20systemd-informational">
  <img alt="Python 3, standard library only" src="https://img.shields.io/badge/python-3%20%C2%B7%20stdlib%20only-3776AB">
  <img alt="Status: early" src="https://img.shields.io/badge/status-early-orange">
</p>

<p align="center">
  <a href="INSTALL.md"><img alt="Install guide" src="https://img.shields.io/badge/%F0%9F%93%A6%20Install%20guide-2ea44f?style=for-the-badge"></a>
  <a href="https://github.com/snkiz/Magrathea/wiki"><img alt="Wiki" src="https://img.shields.io/badge/%F0%9F%93%96%20Wiki-0969da?style=for-the-badge"></a>
  <a href="SECURITY.md"><img alt="Security" src="https://img.shields.io/badge/%F0%9F%94%92%20Security-6e7781?style=for-the-badge"></a>
  <a href="https://ko-fi.com/snkiz"><img alt="Tip on Ko-fi" src="https://img.shields.io/badge/%E2%98%95%20Ko--fi-FF5E5B?style=for-the-badge"></a>
</p>

> [!IMPORTANT]
> **NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.**

<!-- SCREENSHOT: the web page's server list (dark mode). Put images in docs/images/ and uncomment.
<p align="center"><img alt="The Magrathea web page, showing a list of servers" src="docs/images/server-list.png" width="800"></p>
-->

Magrathea runs Minecraft servers as system services on Linux, and manages what they run the way a package
manager does: server jars, mods and settings. It is not a launcher. It starts each server with the same `java`
command you would type yourself, and everything it writes is Minecraft's own files in Minecraft's own layout, so a
server works the same with or without Magrathea. If hosting from a launcher is where most people start, Magrathea
is the next step: a little more to learn, and a server the operating system looks after properly.

You manage your servers from a web page, or with commands that start with `MCS`. It is built for one operator or a
small group, and open enough to learn from. It installs and manages. You decide what runs.

> [!NOTE]
> **Status: early.** In use on a real Ubuntu 24.04 server, and tested on Ubuntu under WSL2 and on GitHub's test machines.

## ✨ What it does

- 🧱 Creates and runs **vanilla, Paper and Fabric** servers, each as its own systemd service. Paper starts, but
  hasn't been run in real use yet.
- ⬇️ Downloads server jars, and mods from **Modrinth**.
- 🛡️ Turns the **whitelist on** by default.
- 🔑 Gives each person their **own login key** for the web page. Only the operator (with root) can make or revoke keys.
- 💾 **Backs up every day**, and lets you test and restore a backup.
- 📀 Copies backups to a **second drive**, once you set that up.
- 📡 Keeps Minecraft's own **remote control off** unless the operator allows it.

<!-- SCREENSHOT: a server's page (console, Mods & jar, Backups). Uncomment when there is one.
<p align="center"><img alt="A server's page in Magrathea, with its console and tabs" src="docs/images/server-page.png" width="800"></p>
-->

## 🧭 Principles

Your server, your call. Magrathea tells you what is risky and lets you choose; nothing is hidden, nothing is locked
in, and it's meant to be learned from. The full list, and the rules the project follows, are in
[PRINCIPLES.md](docs/PRINCIPLES.md).

## 🚀 Get started

> [!WARNING]
> The web page listens on your own machine only and has **no HTTPS yet. Do not put it on the internet.** To reach
> it from another computer, use an SSH tunnel ([INSTALL.md](INSTALL.md) shows how).

You need Linux with systemd, and a user who can use `sudo`. Then follow **[INSTALL.md](INSTALL.md)**: install,
your first login key, your first server and backups.

> [!CAUTION]
> Mods and plugins are code. They can reach what the server can reach, including the backups kept on the same
> machine. Only install mods you trust, and set up the separate backup copy. Everyone with a login key has the
> same access in the web page.

## ❓ FAQ

<details><summary><b>Is Magrathea a launcher?</b></summary>
<br>

No. It runs each server with the same `java` command you would type yourself, as a systemd service, and keeps
everything in Minecraft's own files and layout. Take a server folder out and it still runs without Magrathea.
</details>

<details><summary><b>Does it run on Windows or macOS?</b></summary>
<br>

No. Linux with systemd only. It has been tested on Ubuntu under WSL2 on Windows, which is a real Linux, but
Windows itself is not planned.
</details>

<details><summary><b>Can I put the web page on the internet?</b></summary>
<br>

Not as it is: there is no HTTPS yet. Use an SSH tunnel from your own computer. Proper HTTPS through a reverse proxy
is planned.
</details>

<details><summary><b>Which servers and mods does it support?</b></summary>
<br>

Vanilla, Paper and Fabric servers, and mods from Modrinth. NeoForge, CurseForge downloads, Hangar (Paper plugins)
and modpacks are not done yet. For a CurseForge-only mod, download it from their site and upload the jar on the
server's Files tab.
</details>

<details><summary><b>Can I bring my existing server, or take mine with me?</b></summary>
<br>

Yes. Each server is an ordinary server folder in Minecraft's own layout under `/opt/minecraft/instance/`. Nothing is
repackaged.
</details>

<details><summary><b>How do I let friends help run it?</b></summary>
<br>

Make each person their own login key with `sudo MCSkey add <name>`, and revoke it with `sudo MCSkey revoke <name>`
when they leave. Everyone with a key has the same access, so also set up the separate backup copy: helpers and mods
cannot delete that one.
</details>

<details><summary><b>What about RCON?</b></summary>
<br>

Off by default, and switched off again at every start. The operator can allow it, or Minecraft's newer management
server, per server with `sudo MCSrcon enable <server>`. Read the warning it shows first: RCON is unencrypted and is
not tied to a login key.
</details>

<details><summary><b>Does it work on SteamOS or Fedora Silverblue?</b></summary>
<br>

Not yet. Atomic systems make it hard to run system services on the host, so the plan is to run Magrathea inside a
distrobox there.
</details>

<details><summary><b>How do I remove it?</b></summary>
<br>

Run `./MCSuninstall --dry-run` to see what would go, then `./MCSuninstall`. It keeps your servers, backups and
settings unless you add `--purge`. [INSTALL.md](INSTALL.md#uninstalling) has the details.
</details>

<details><summary><b>Is it free?</b></summary>
<br>

Yes, under the AGPL-3.0. If it's useful to you, you can leave a tip on [Ko-fi](https://ko-fi.com/snkiz).
</details>

## 🔧 Under the hood

<details><summary><b>Why systemd</b></summary>
<br>

Few public projects use systemd for more than starting things at boot. Magrathea leans on it for most of the
plumbing, so there is less of its own code to read and trust. Each part below replaces something you would
otherwise write by hand.

- **One unit per server** (`MCS@.service`). `MCS@survival` is the server called survival. systemd runs it as the
  `minecraft` user, restarts it if it crashes, stops it cleanly and sends its output to the journal.
- **A console pipe** (`MCS@.socket`). Each server gets an input pipe that only the `minecraft` user can write to.
  Commands from the web page reach the server through it.
- **Timers** (`MCSbackup.timer`, `MCSoffbox.timer`). Scheduled backups and the off-box copy run from systemd
  timers.
- **The web page as a service** (`MCSweb.service`).
- **A polkit rule** (`MCS.rules`). It lets the web page start, stop and restart the `MCS@` server units and nothing
  else. It cannot enable units or touch any other service.
- **A key broker** (`MCScred.socket`, `MCScred.service`). See Security, below.

Considered, not used: socket activation, which starts a server on the first connection. It works in principle,
but a Minecraft server boots too slowly, so the first player's client would time out.
</details>

<details><summary><b>Security</b></summary>
<br>

Keys for outside services are held by a key broker (`MCScred`); today that means CurseForge. It runs as a
throwaway user of its own, and systemd hands it the keys from a root-only folder, so the `minecraft` user, and any
mods, never see them. The web page and MCSfetch tell it what to ask over a local socket; it makes the request and
hands back the answer, never the key.

Each person gets their own web login key. Only a hash of it is kept, it is shown once when it is made, and only
root can make or revoke one (`sudo MCSkey add|revoke <name>`): the web page can check a key but cannot change the
key file. Revoking a key ends its sessions at once, and too many wrong keys from one address locks it out for ten
minutes.

[SECURITY.md](SECURITY.md) says what was reviewed, what is still open, and how to report a problem.
</details>

<details><summary><b>What it talks to</b></summary>
<br>

Magrathea downloads from Mojang, PaperMC, Fabric and Modrinth, and from CurseForge if that is set up. Their terms
apply to what you do with their services and files.
</details>

<details><summary><b>Testing</b></summary>
<br>

The test scripts are in [tests/](tests/README.md) in this repository; release downloads leave them out. They
create and delete the real `minecraft` user and servers, so they are **only for a throwaway machine**. Cleaning
them up and running them automatically is [issue #45](https://github.com/snkiz/Magrathea/issues/45).
</details>

<details><summary><b>Not planned</b></summary>
<br>

Not planned means not now. Things can change.

- Windows or Bedrock.
- Docker-style images. Others already do that well.
- Paid or multi-customer hosting.
- Installing mods on players' computers.
</details>

## 📜 How it was made

Much of the code, including the Python and the permission setup, was written with Claude Code. The design, the
decisions and the testing are the maintainer's. [Archive-v1](Archive-v1) is where the project started. It is the
maintainer's own work, kept for history. Do not install it.

## ⚖️ License and forks

AGPL-3.0, see [LICENSE](LICENSE). The fonts and art are not covered by the AGPL and keep their own licences,
listed in [NOTICE](NOTICE).

You are free to fork Magrathea under the AGPL-3.0. A fork does not get the project's keys, name or art:

- The CurseForge key in `curseforge-project` (once approved) was issued to this project. Remove it, or put your
  own in its place.
- The User-Agent in `mcs/lib/MCS/mcsfetch.py` (the `UA` line) names Magrathea and this repository. Change it to
  your fork's name and your own repository's URL. PaperMC requires every request to name the software and give a
  contact (a URL is enough), and Modrinth and Hangar ask for the same; requests that look generic can be blocked.
- The art is not under the AGPL and does not come with a fork.
- Give your fork its own name, and say that it is not Magrathea.

Magrathea is not affiliated with or endorsed by Mojang, Microsoft, Modrinth or CurseForge.
