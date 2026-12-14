"use strict";
/* MCS web UI. No dependencies. All text goes in via textContent, never innerHTML. */

const $app = document.getElementById("app");
const state = { servers: [], current: null, tab: "console", settings: {}, es: null, poll: null, pending: {}, jobs: [], machine: null };

/* ---------- helpers ---------- */
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}
/* Small line icons for the header, drawn here (no icon font, nothing fetched). Each is a list of SVG path outlines on a
   24 x 24 grid, drawn in the button's text colour. The button always carries the name too, for screen readers. */
const ICONS = {
  settings: ["M4 6h9", "M17 6h3", "M13 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0", "M4 12h3", "M11 12h9", "M7 12a2 2 0 1 0 4 0a2 2 0 1 0 -4 0", "M4 18h11", "M19 18h1", "M15 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0"],
  signout: ["M14 4H6v16h8", "M10 12h10", "M16 8l4 4-4 4"],
  bell: ["M6 17V11a6 6 0 0 1 12 0v6", "M4 17h16", "M10 20h4"],
  players: ["M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6", "M3 20a6 6 0 0 1 12 0", "M16 5a3 3 0 0 1 0 6", "M18 14a6 6 0 0 1 3 6"],
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: "18", height: "18", fill: "none", stroke: "currentColor",
    "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false" })) svg.setAttribute(k, v);
  for (const d of ICONS[name]) { const p = document.createElementNS(ns, "path"); p.setAttribute("d", d); svg.append(p); }
  return svg;
}
/* A header button: icon plus a label that hides on narrow screens. aria-label keeps the name when the label is hidden. */
const iconBtn = (name, label, attrs) => h("button", { class: "btn small icon-btn", "aria-label": label, title: label, ...attrs }, icon(name), h("span", { class: "lbl" }, label));
const fmtBytes = (n) => n == null ? "–" : n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : n > 1e3 ? (n / 1e3).toFixed(0) + " KB" : n + " B";
const fmtNum = (n) => n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(0) + "k" : String(n);

function toast(msg, bad) {
  const t = h("div", { class: "toast" + (bad ? " bad" : "") }, msg);
  document.getElementById("toasts").append(t);
  setTimeout(() => t.remove(), bad ? 8000 : 3500);
}

async function api(method, path, body) {
  const opt = { method, headers: { "X-MCS": "1" }, credentials: "same-origin" };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (r.status === 401 && !path.endsWith("/login")) { showLogin(); throw new Error("login required"); }
  if (!r.ok) throw new Error((data && data.error) || `request failed (${r.status})`);
  return data;
}
const act = (p) => p.catch((e) => { toast(e.message, true); throw e; });

/* ---------- login ---------- */
function showLogin() {
  stopStreams();
  clearInterval(state.poll);  // or each refresh gets "login required" and redraws this page, wiping what is being typed
  /* Pop-ups, job output and messages sit outside the app's own box: take them down too, or they stay readable here. */
  document.querySelectorAll(".modal-bg, .dock").forEach((el) => el.remove());
  state.jobs = [];
  document.getElementById("toasts").replaceChildren();
  const err = h("div", { class: "err", role: "alert" });
  const input = h("input", { type: "password", id: "tok", autocomplete: "current-password", placeholder: "paste your key", required: true });
  $app.replaceChildren(h("div", { class: "login" }, h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault(); err.textContent = "";
    try { await api("POST", "/api/login", { key: input.value }); boot(); } catch (x) { err.textContent = x.message; }
  } },
    h("div", { class: "brand" }, h("i"), "Magrathea"),
    h("p", { class: "muted" }, "Paste your access key. Keys are made only in a terminal on the server, one per person, and shown once. Ask whoever runs this server, or if that is you, run:"),
    h("p", {}, h("code", { class: "mono" }, "sudo MCSkey add <your name>")),
    h("div", { class: "field" }, h("label", { for: "tok" }, "Access key"), input),
    err, h("button", { class: "btn primary", type: "submit" }, "Sign in")), footer()));
  input.focus();
}

/* ---------- seasonal colours ---------- */
/* On from 1 December to 1 January by this computer's clock. The off switch is a per-browser preference, not a server setting. */
const SEASON_KEY = "mcs-season-off";
let seasonOff = false;
try { seasonOff = localStorage.getItem(SEASON_KEY) === "1"; } catch { /* storage blocked: leave it on */ }
const inSeason = (d = new Date()) => d.getMonth() === 11 || (d.getMonth() === 0 && d.getDate() === 1);
function applySeason() {
  if (inSeason() && !seasonOff) document.documentElement.dataset.season = "xmas";
  else delete document.documentElement.dataset.season;
}
function setSeasonOff(off) {
  seasonOff = off;
  try { localStorage.setItem(SEASON_KEY, off ? "1" : "0"); } catch { /* private window: lasts until the page is closed */ }
  applySeason();
}
applySeason();

/* ---------- app shell ---------- */
async function boot() {
  try {
    const a = await api("GET", "/api/auth");
    if (!a.authed) return showLogin();
    state.settings = await api("GET", "/api/settings");
  } catch { return showLogin(); }
  buildShell();
  window.addEventListener("hashchange", route);
  await refreshServers();
  route();
  refreshNotices();
  refreshMachine();
  clearInterval(state.poll);
  let tick = 0;
  state.poll = setInterval(() => { if (!document.hidden) { applySeason(); refreshServers(); refreshMachine(); if (++tick % 8 === 0) refreshNotices(); } }, 4000);
}

/* Project links: plain links to other sites, opened in a new tab. Nothing is loaded from them, and noreferrer
   (with the page's no-referrer header) means the other site is not told which address this page is on. */
const outLink = (href, label) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, `${label} ↗`);
/* Said once, in plain words, on every page. */
const footer = () => h("footer", { class: "foot" },
  h("p", { class: "links" },
    outLink("https://github.com/snkiz/Magrathea", "Magrathea on GitHub"), " · ",
    outLink("https://github.com/snkiz/Magrathea/issues", "Report a bug"), " · ",
    outLink("https://github.com/snkiz/Magrathea/security", "Report a security problem (privately)"), " · ",
    outLink("https://ko-fi.com/snkiz", "Support Magrathea")),
  h("p", {}, h("strong", {}, "NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.")),
  h("p", {}, "Magrathea is an independent community tool. It is not affiliated with or endorsed by Mojang, Microsoft, Modrinth or CurseForge. Minecraft is a trademark of Mojang Synergies AB."),
  h("p", {}, "Typefaces: Shantell Sans, SIL Open Font License. Console: Serious Shanns, MIT License."));

function buildShell() {
  $app.replaceChildren(h("div", { class: "shell" },
    h("header", { class: "topbar" },
      /* The home page is the server list at every width (maintainer, 2026-12-07): the name takes you there. */
      h("a", { class: "brand home-btn", id: "homebtn", href: "#/", "aria-label": "Magrathea: all servers" }, h("i"), h("span", { class: "brand-word" }, "Magrathea")),
      /* The whole machine at a glance (#18): the server's clock, then memory, swap, disk and load. Filled by renderMachine. */
      h("span", { class: "spacer" }),
      h("div", { class: "sys-clock", id: "sysclock", title: "The time on the server computer" }),
      h("div", { class: "sys-stats", id: "sysstats", "aria-label": "This machine" },
        ["RAM", "Swap", "Disk", "Load"].map((label) => h("span", { class: "stat", "data-stat": label }, h("span", { class: "muted" }, label), " –"))),
      h("button", { class: "btn small notice-btn", id: "noticebtn", hidden: true, "aria-haspopup": "true", onclick: () => { noticeUi.open = !noticeUi.open; renderNotices(); } }),
      iconBtn("settings", "Settings", { onclick: openSettings }),
      iconBtn("signout", "Sign out", { onclick: async () => { await api("POST", "/api/logout", {}); location.hash = ""; showLogin(); } })),
    h("main", { class: "main", id: "main" }),
    h("div", { class: "notices", id: "notices", role: "status", hidden: true }),
    footer()));
  if (!noticeUi.wired) {
    noticeUi.wired = true;  // click anywhere else, or press Escape, to close the list
    /* Ask where the click started, not where its target is now: the button redraws its own label, which detaches what was clicked. */
    document.addEventListener("click", (e) => { if (noticeUi.open && !e.composedPath().some((el) => el.id === "notices" || el.id === "noticebtn")) { noticeUi.open = false; renderNotices(); } });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && noticeUi.open) { noticeUi.open = false; renderNotices(); } });
    /* and so does the players panel, where it is a panel (narrow screens) */
    document.addEventListener("click", (e) => { if (playersOpen() && !e.composedPath().some((el) => el.id === "players" || el.id === "playersbtn")) togglePlayers(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && playersOpen()) togglePlayers(false, true); });
  }
}

/* ---------- cautions for a running server ----------
   Mods, plugins, the jar and most settings are only read when the server starts. Changing them while it runs can crash it or
   simply do nothing. MCS does not forbid it (caution tape, not a cage): it asks first, then reminds you to restart. */
const isUp = (s) => !!s && ["active", "activating"].includes(s.state);
const liveServer = (name) => state.servers.find((x) => x.name === name);
try { state.pending = JSON.parse(sessionStorage.getItem("mcs-pending") || "{}"); } catch { state.pending = {}; }
function savePending() { try { sessionStorage.setItem("mcs-pending", JSON.stringify(state.pending)); } catch { /* fine without it */ } }
function okToChange(name, what) {
  if (!isUp(liveServer(name))) return true;
  return confirm(`${name} is running.\n\n${what} while a server runs can make it crash or behave strangely, because it only loads these when it starts. The safest way is to stop it first.\n\nGo ahead anyway? You will get a reminder to restart.`);
}
function markPending(name, reason) {
  const srv = liveServer(name);
  if (!isUp(srv)) return;  // stopped: the next start picks the change up
  const p = state.pending[name] || { since: srv.since, reasons: [] };
  if (!p.reasons.includes(reason)) p.reasons.push(reason);
  state.pending[name] = p; savePending();
  noticeUi.open = true; renderNotices();
}
function prunePending() {  // a stop or a restart applies the changes
  let changed = false;
  for (const [name, p] of Object.entries(state.pending)) {
    const srv = liveServer(name);
    if (!srv || !isUp(srv) || srv.since !== p.since) { delete state.pending[name]; changed = true; }
  }
  if (changed) { savePending(); renderNotices(); }
}
function pendingNotices() {
  return Object.entries(state.pending).map(([name, p]) => ({
    id: "pending:" + name, level: "warn", server: name, tab: null,
    text: `${name} is running, so these only take effect after a restart: ${p.reasons.join(", ")}.`,
    action: { label: "Restart now", fn: () => { if (confirm(`Restart ${name} now? Players are warned first and disconnected for a minute or two.`)) serverAction(name, "restart"); } },
  }));
}
/* The note at the top of the Settings, Mods and Files tabs of a running server. Before any change it is one quiet line;
   once a change is waiting for a restart it turns into the yellow note, with the same Restart now button as the notice.
   renderNotices() refreshes it, so it changes as soon as something is saved. */
function runNote(name) { const el = h("div", { id: "runnote", "data-server": name }); fillRunNote(el); return el; }
function fillRunNote(el = document.getElementById("runnote")) {
  if (!el) return;
  const name = el.dataset.server, p = state.pending[name];
  if (!isUp(liveServer(name))) el.replaceChildren();
  else if (!p) el.replaceChildren(h("p", { class: "muted small" }, "This server is running. Mods, plugins, the jar and most settings are only read when it starts."));
  else el.replaceChildren(h("div", { class: "note warn row" }, h("span", { class: "grow" }, `Waiting for a restart: ${p.reasons.join(", ")}.`),
    h("button", { class: "btn small", onclick: pendingNotices().find((n) => n.server === name).action.fn }, "Restart now")));
}

/* ---------- the server's icon (#63) ----------
   server-icon.png when the server has a real 64 x 64 one, with its border in the state's colour (maintainer, 2026-12-07); the state's
   word is always beside it, so colour is never the only clue. Without one, the plain tile with the state dot, as before. */
function srvIcon(s) {
  if (!s.icon) return h("span", { class: "srv-icon", "aria-hidden": "true" }, h("span", { class: "dot " + s.state }));
  return h("span", { class: "srv-icon has-img " + s.state, "aria-hidden": "true" },
    h("img", { src: `/api/instances/${encodeURIComponent(s.name)}/icon?v=${s.icon}`, alt: "", width: "64", height: "64" }));
}

/* ---------- the machine at a glance (#18) ---------- */
async function refreshMachine() {
  try { state.machine = await api("GET", "/api/machine"); } catch { return; }
  renderMachine();
  const cur = state.servers.find((s) => s.name === state.current);
  if (cur) updateHeader(cur);
  else if (!state.current) renderHome();
}
/* The server's clock, hours and minutes, with its zone (#18, #19). */
function clockText() {
  const tz = state.settings.tz || {}, now = new Date(), parts = { hour: "2-digit", minute: "2-digit" };
  if (tz.name) {
    try { return now.toLocaleTimeString(undefined, { ...parts, timeZone: tz.name, timeZoneName: "short" }); } catch { /* fall through */ }
  }
  if (typeof tz.offset !== "number") return now.toLocaleTimeString(undefined, parts);
  return `${new Date(now.getTime() + tz.offset * 60000).toLocaleTimeString(undefined, { ...parts, timeZone: "UTC" })} ${tz.abbr || ""}`.trim();
}
function renderMachine() {
  const clock = document.getElementById("sysclock"), box = document.getElementById("sysstats"), m = state.machine;
  if (clock) clock.textContent = clockText();
  if (!box || !m) return;
  const set = (label, value, title, cls = "") => {
    const el = box.querySelector(`[data-stat="${label}"]`);
    if (!el) return;
    el.className = "stat " + cls; el.title = title;
    el.replaceChildren(h("span", { class: "muted" }, label), " ", value);
  };
  set("RAM", fmtBytes(m.mem_available), `${fmtBytes(m.mem_available)} of ${fmtBytes(m.mem_total)} memory free on this machine`);
  set("Swap", m.swap_total ? fmtBytes(m.swap_used) : "none", m.swap_total ? `${fmtBytes(m.swap_used)} of ${fmtBytes(m.swap_total)} swap in use` : "This machine has no swap");
  set("Disk", fmtBytes(m.disk_free), `${fmtBytes(m.disk_free)} of ${fmtBytes(m.disk_total)} free on the disk that holds the servers and backups` +
    (m.disk_low ? ". Getting full: see the notice." : ""), m.disk_low ? "warn-text" : "");
  if (m.load) {
    /* The 5-minute average, coloured by the last minute (maintainer, PR #97): busy from 70% of the cores, overloaded from all of them. */
    const per = m.load[0] / (m.cpus || 1);
    set("Load", m.load[1].toFixed(2), `Load average ${m.load.map((x) => x.toFixed(2)).join(", ")} over 1, 5 and 15 minutes, as in top or htop, on ${m.cpus} cores.` +
      (per >= 1 ? " Overloaded in the last minute." : per >= 0.7 ? " Busy in the last minute." : ""), per >= 1 ? "bad-text" : per >= 0.7 ? "warn-text" : "");
  }
}
/* How much room a server's folder takes, as last counted (null until the first count is in). */
const folderSize = (name) => state.machine && state.machine.sizes ? state.machine.sizes[name] ?? null : null;

/* ---------- notices: a button in the header that opens a list of things the owner should hear about ---------- */
const noticeUi = { open: false, list: [], seen: new Set(), wired: false };
const WEEK = 7 * 24 * 3600 * 1000;
/* Which notices can be hidden, and for how long (#60).
   - Problems (bad) cannot be hidden: they go away by themselves once fixed.
   - "Restart needed" goes away after the restart.
   - Warnings are acknowledged with "I understand". A nearly full backup drive only gets worse, so it comes back after a week.
   - Info is just information: "Got it" hides it. The off-box nudge is the exception: it comes back after a week, because it is there for a reason.
   Hidden notices are remembered in this browser only; Settings can bring them back. */
/* Memory and disk on this machine change with time, so "I understand" lasts a week there too. */
const NOTICE_SNOOZE = { "offbox:none": WEEK, "offbox:full": WEEK, "machine:memory": WEEK, "machine:disk": WEEK };
/* The button each notice's tab gets. Before #96 every tab but mods said "Open backups". */
const NOTICE_TABS = { mods: "Open mods", backups: "Open backups", console: "Open console", settings: "Open settings" };
function noticeRule(n) {
  if (n.job) return null;
  if (n.id.startsWith("pending:")) return { why: "Goes away after the restart." };
  if (n.level === "bad") return { why: "Goes away by itself once it is fixed." };
  const ms = NOTICE_SNOOZE[n.id] || Infinity;
  const label = n.level === "warn" ? "I understand" : ms === Infinity ? "Got it" : "Remind me later";
  return { label, ms, title: ms === Infinity ? "Hide this notice" : "Hide for a week" };
}
const isHidden = (n) => { const r = noticeRule(n), at = dismissed()[n.id]; return !!(r && r.ms && at && Date.now() - at < r.ms); };
function dismissed() {
  try {
    const m = JSON.parse(localStorage.getItem("mcs-dismissed") || "{}");
    return Array.isArray(m) ? {} : m;
  } catch { return {}; }
}
function dismiss(id) { try { localStorage.setItem("mcs-dismissed", JSON.stringify({ ...dismissed(), [id]: Date.now() })); } catch { /* private window: it just comes back */ } }
/* text with `commands` in backticks: the commands are shown as code */
const rich = (t) => h("span", {}, t.split("`").map((part, i) => i % 2 ? h("code", {}, part) : part));
function showHowto(title, lines) {
  const bg = modal(h("div", {}, h("h2", {}, title), ...lines.map((l) => h("p", {}, rich(l))), h("div", { class: "row end" }, h("button", { class: "btn primary", onclick: () => bg.remove() }, "Got it"))));
}
async function refreshNotices() {
  let list;
  try { list = await api("GET", "/api/notices"); } catch { return; }
  noticeUi.list = list.filter((n) => !isHidden(n));
  const fresh = noticeUi.list.filter((n) => n.level === "bad" && !noticeUi.seen.has(n.id));  // a new problem opens the list once
  fresh.forEach((n) => noticeUi.seen.add(n.id));
  if (fresh.length) noticeUi.open = true;
  renderNotices();
}
function renderNotices() {
  const btn = document.getElementById("noticebtn"), box = document.getElementById("notices");
  if (!btn || !box) return;
  fillRunNote();
  const list = [...jobNotices(), ...pendingNotices(), ...noticeUi.list];
  const worst = list.some((n) => n.level === "bad") ? "bad" : list.some((n) => n.level === "warn") ? "warn" : "info";
  btn.hidden = !list.length;
  btn.className = "btn small icon-btn notice-btn " + worst;
  btn.setAttribute("aria-label", `Notices: ${list.length}`);
  btn.setAttribute("aria-expanded", String(noticeUi.open && list.length > 0));
  btn.replaceChildren(icon("bell"), h("span", { class: "lbl" }, "Notices"), h("b", {}, String(list.length)));
  box.hidden = !(noticeUi.open && list.length > 0);
  box.replaceChildren(...list.map((n) => { const rule = noticeRule(n); return h("div", { class: "notice " + n.level },
    h("div", { class: "grow" }, n.text),
    rule && rule.why ? h("div", { class: "muted small" }, rule.why) : null,
    h("div", { class: "row end" },
      rule && rule.label ? h("button", { class: "btn small", title: rule.title, onclick: () => { dismiss(n.id); refreshNotices(); } }, rule.label) : null,
      n.job ? h("button", { class: "btn small", onclick: () => { noticeUi.open = false; n.job.unfold(); } }, "Show the log") : null,
      n.job && n.job.state !== "running" ? h("button", { class: "btn small", onclick: () => n.job.close() }, "Close") : null,
      n.link ? h("a", { class: "btn small", href: n.link, target: "_blank", rel: "noopener noreferrer" }, "Release notes") : null,
      n.howto ? h("button", { class: "btn small", onclick: () => { noticeUi.open = false; renderNotices(); showHowto("A separate copy of your backups", n.howto); } }, "How to set it up") : null,
      n.action ? h("button", { class: "btn small primary", onclick: () => { noticeUi.open = false; renderNotices(); n.action.fn(); } }, n.action.label) : null,
      n.server && n.tab === "lastrun" ? h("button", { class: "btn small", onclick: () => { noticeUi.open = false; renderNotices(); showLastRun(n.server); } }, "Show the last run") : null,
      n.server && n.tab && n.tab !== "lastrun" ? h("button", { class: "btn small", onclick: () => { noticeUi.open = false; renderNotices(); location.hash = `#/s/${n.server}/${n.tab}`; } }, NOTICE_TABS[n.tab] || "Open") : null)); }));
}

async function refreshServers() {
  try { state.servers = await api("GET", "/api/instances"); } catch { return; }
  prunePending();
  const cur = state.servers.find((s) => s.name === state.current);
  if (cur) { updateHeader(cur); if (state.tab === "console" && state.consoleRun != null && cur.run !== state.consoleRun) reopenConsole(cur); }
  else if (!state.current) renderHome();
}

/* A Velocity proxy (#88) has no world, whitelist or server.properties: players pass through it to game servers. */
const portText = (s) => s.port ? `port ${s.port}` : "port not set (see velocity.toml)";
const kindText = (s) => s.type && s.mc ? `${s.type} ${s.mc}` : s.proxy ? "Velocity proxy, no jar yet" : s.configured ? "version not recorded" : "no server jar yet";
const PAPERMC = ["paper", "folia", "velocity"];

/* ---------- home: one card per server, and a tile to make a new one ----------
   Each card is a quick panel for its server (#64): icon, state, players, memory, disk, version and port, the same
   indicators as the server's header, and Start / Restart / Stop, with the tick rate on request. The card's name is
   the link to the server's page, stretched over the card, so a click anywhere but a button opens the server. */
const tickShown = {};  // server name -> { text, until }: the last tick-rate answer, shown on its button for a while
const TICK_SHOW_MS = 15000;
function renderHome() {
  const main = document.getElementById("main");
  if (!main) return;
  const now = Date.now();
  const sig = JSON.stringify([state.servers.map((s) => [s.name, s.state, s.online, s.max_players, s.type, s.mc, s.port, s.enabled, s.icon, s.ended, s.restarts,
    s.state === "active" ? Math.round((s.memory || 0) / 5e7) : 0, Math.round((folderSize(s.name) || 0) / 5e7)]),
    Object.entries(tickShown).filter(([, t]) => t.until > now), state.deleted]);
  if (main.dataset.home === sig) return;  // unchanged: leave the page alone so focus is not lost
  main.dataset.home = sig;
  main.replaceChildren(...[h("h1", {}, "Servers"),
    proxyCard(),  /* the door first: above the game servers it fronts (maintainer, 2026-12-09) */
    state.servers.some((s) => !s.proxy) ? null : h("p", { class: "muted" }, "No game servers yet. Create your first one to get started."),
    h("div", { class: "home-grid" }, ...state.servers.filter((s) => !s.proxy).map(homeCard),
      h("button", { class: "srv-card new-tile", onclick: openCreate }, h("span", { class: "plus", "aria-hidden": "true" }, "+"), h("span", { class: "nm" }, "New server"))),
    deletedCard()].filter(Boolean));
}

/* ---------- the proxy (Velocity milestone) ----------
   Laid out like Deleted servers: one row per Velocity proxy, out of the game-server grid (maintainer, 2026-12-09: use it,
   it doesn't need to be perfect yet). Shown only when there is a proxy. What it fronts comes with #50 and #90. */
function proxyCard() {
  const list = state.servers.filter((s) => s.proxy);
  if (!list.length) return null;
  return h("section", { class: "card deleted-card proxy-card", "aria-label": "Proxy" },
    h("h2", {}, list.length > 1 ? "Proxies" : "Proxy"),
    h("p", { class: "muted small" }, "Velocity is the door: players connect to it and it passes them on to the game servers behind it. Its settings are in velocity.toml for now."),
    h("ul", { class: "deleted-list" }, ...list.map((s) => {
      const up = s.state === "active", busy = ["activating", "deactivating"].includes(s.state);
      return h("li", {},
        h("span", { class: "dot " + s.state }),
        h("div", { class: "grow" }, h("a", { href: `#/s/${encodeURIComponent(s.name)}/console` }, h("strong", {}, s.name)),
          h("span", { class: "muted small" }, ` ${kindText(s)} · ${portText(s)}` + (up && s.memory ? ` · RAM ${fmtBytes(s.memory)}` : "")),
          h("div", { class: "muted small" }, up ? "running" : s.state)),
        h("button", { class: "btn small primary", disabled: up || busy, onclick: () => serverAction(s.name, "start") }, "Start"),
        h("button", { class: "btn small danger", disabled: !up && !busy, onclick: () => serverAction(s.name, "stop") }, "Stop"));
    })));
}

/* ---------- deleted servers (#77) ----------
   Only shown when MCSdelete has left at least one final backup. Restore puts the server back under its old name;
   deleting the final backup for good stays on the server computer, where it asks for the folder's name typed. */
async function refreshDeleted() {
  try { state.deleted = await api("GET", "/api/deleted"); } catch { return; }
  if (!state.current) renderHome();
}
function deletedCard() {
  const list = state.deleted || [];
  if (!list.length) return null;
  return h("section", { class: "card deleted-card", "aria-label": "Deleted servers" },
    h("h2", {}, "Deleted servers"),
    h("p", { class: "muted small" }, "MCSdelete keeps one final backup of each server it deletes. Restoring puts the server back, stopped, under its old name. The final backup stays here until you remove it."),
    h("ul", { class: "deleted-list" }, ...list.map((d) => {
      const why = d.exists ? `A server called ${d.name} exists now, so this can't be restored over it.` : !d.restorable ? "This folder does not hold exactly one final backup, so it is left alone." : null;
      return h("li", {},
        h("div", { class: "grow" }, h("strong", {}, d.name), h("span", { class: "muted small" }, ` deleted ${d.deleted ? fmtTime(d.deleted) : "(date unknown)"} · ${fmtBytes(d.size)}`),
          why ? h("div", { class: "small warn-text" }, why) : null,
          h("div", { class: "muted small" }, "Remove for good, on the server computer: ", h("code", { class: "mono" }, `MCSdelete backups ${d.folder}`))),
        h("button", { class: "btn small", disabled: !!why, onclick: () => restoreDeleted(d) }, "Restore"));
    })));
}
function restoreDeleted(d) {
  if (!confirm(`Put ${d.name} back as it was when it was deleted?\n\nIt comes back stopped, with start at boot off. Its final backup stays in the Deleted servers list until you remove it.`)) return;
  startJob(api("POST", `/api/deleted/${encodeURIComponent(d.folder)}/restore`, { confirm: true }), () => { refreshDeleted(); refreshServers(); });
}
function homeCard(s) {
  const up = s.state === "active", busy = ["activating", "deactivating"].includes(s.state);
  const size = folderSize(s.name);
  const stats = [up && s.memory ? `RAM ${fmtBytes(s.memory)}` : null, size != null ? `Disk ${fmtBytes(size)}` : null].filter(Boolean);
  const version = [kindText(s), portText(s)];
  /* Same plain indicator as the header (#48); the proxy one is hidden until Velocity support is in. */
  const boot = h("span", { class: "status-chip" }, h("span", { class: "dot " + (s.enabled ? "active" : "inactive") }), "AutoStart ", s.enabled ? "On" : "Off");
  /* Short, so they fit beside AutoStart (and Proxy, later) on a full card; the title and the notice say the rest. */
  const note = s.restarts > 0 && isUp(s) ? h("span", { class: "tag warn", title: "It stopped unexpectedly and systemd restarted it. The console's Last run shows what happened." }, "crashed")
    : s.state === "inactive" && s.ended && s.ended !== "clean" ? h("span", { class: "tag warn", title: "The last run was forced to stop, so the world may not be fully saved." }, "forced stop") : null;
  const tick = tickCommand(s);
  const shown = tickShown[s.name] && tickShown[s.name].until > Date.now() ? tickShown[s.name].text : null;
  return h("div", { class: "srv-card quick" },
    h("div", { class: "qc-top" }, srvIcon(s),
      h("a", { class: "nm", href: `#/s/${encodeURIComponent(s.name)}/console` }, s.name),
      h("span", { class: "badge " + s.state }, h("span", { class: "dot " + s.state }), s.state === "active" ? "running" : s.state)),
    /* second line: memory and disk, with the same players button as the server header at the right end. It opens the
       server with its players panel out (maintainer, 2026-12-07). */
    h("div", { class: "qc-line" }, h("span", { class: "small grow" }, stats.join(" · ")),
      (() => { const b = playersBtn(s, () => { state.openPlayers = s.name; location.hash = `#/s/${encodeURIComponent(s.name)}/console`; });
        b.removeAttribute("id"); b.removeAttribute("aria-controls"); b.removeAttribute("aria-expanded"); b.classList.add("qc-players"); return b; })()),
    h("span", { class: "muted small" }, version.join(" · ")),
    h("div", { class: "qc-chips" }, boot, note),
    h("div", { class: "qc-btns" },
      h("button", { class: "btn small primary", disabled: up || busy, onclick: () => serverAction(s.name, "start") }, "Start"),
      h("button", { class: "btn small", disabled: !up && !busy, onclick: () => serverAction(s.name, "restart") }, "Restart"),
      h("button", { class: "btn small danger", disabled: !up && !busy, onclick: () => serverAction(s.name, "stop") }, "Stop"),
      tick ? h("button", { class: "btn small tick-btn", disabled: !up, "aria-live": "polite", title: `Asks the server how fast it is ticking (sends "${tick}" to its console)`,
        onclick: (e) => askTick(s, e.currentTarget) }, shown || "Tick rate") : null));
}
/* Ask once, on request (maintainer, 2026-12-07): a timer would put a command in the console and the log every few seconds.
   The answer stays on the button for 15 seconds, then it goes back to its label. */
async function askTick(s, btn) {
  btn.disabled = true; btn.textContent = "Asking…";
  let text;
  try { text = (await api("POST", `/api/instances/${encodeURIComponent(s.name)}/tick`, {})).text; } catch (e) { text = "No answer"; toast(e.message, true); }
  tickShown[s.name] = { text, until: Date.now() + TICK_SHOW_MS };
  const again = () => { const main = document.getElementById("main"); if (main && !state.current) { delete main.dataset.home; renderHome(); } };
  again();
  setTimeout(again, TICK_SHOW_MS + 100);
}

/* ---------- routing ---------- */
function stopStreams() { if (state.es) { state.es.close(); state.es = null; } state.consoleRun = null; }

function route() {
  const main = document.getElementById("main");
  if (!main) return;
  stopStreams();
  if (playersOpen()) togglePlayers(false);
  const m = location.hash.match(/^#\/s\/([^/]+)(?:\/([a-z]+))?/);
  if (!m) {
    state.current = null;
    delete main.dataset.home;
    renderHome();
    refreshDeleted();
    return;
  }
  state.current = decodeURIComponent(m[1]);
  state.tab = m[2] || "console";
  delete main.dataset.home;
  renderServer();
}

const TABS = [["console", "Console"], ["settings", "Settings"], ["mods", "Mods & jar"], ["files", "Files"], ["backups", "Backups"], ["logs", "Logs"]];

function renderServer() {
  const main = document.getElementById("main");
  const s = state.servers.find((x) => x.name === state.current);
  if (!s) { main.replaceChildren(h("div", { class: "empty" }, "That server does not exist.")); return; }
  const body = h("div", { id: "tabbody" });
  /* The players panel is kept while switching tabs of the same server, so nothing typed in it is lost. */
  const old = document.getElementById("players");
  const keep = old && old.dataset.server === s.name;
  const panel = keep ? old : h("aside", { class: "players", id: "players", "aria-label": "Players", "data-server": s.name });
  main.replaceChildren(h("div", { class: "srv-layout" }, h("div", { class: "srv-main" },
    h("div", { class: "srv-head", id: "head" }),
    h("div", { class: "srv-controls", id: "controls" }),
    h("div", { class: "tabs", role: "tablist" }, TABS.map(([id, label]) =>
      h("button", { class: "tab", role: "tab", "aria-selected": String(id === state.tab), onclick: () => { location.hash = `#/s/${s.name}/${id}`; } }, label))),
    body), panel));
  if (!keep) fillPlayers(s);
  updateHeader(s);
  ({ console: tabConsole, settings: tabSettings, mods: tabMods, files: tabFiles, backups: tabBackups, logs: tabLogs }[state.tab] || tabConsole)(body, s);
  /* From a home card's players button: open the players panel too, where it is a fold (narrower windows). */
  if (state.openPlayers === s.name) { state.openPlayers = null; if (!playersOpen() && matchMedia("(max-width: 1100px)").matches) togglePlayers(true); }
}

/* The server page header. Two parts:
   - the title bar (#head): the server's icon, its name and state, and a line with memory and disk use under the name.
     It stays at the top while the page scrolls, so the server's name and state are always in sight.
   - the controls (#controls): Start, Restart, Stop on one row with start-at-boot status, and a line under them
     with the version, jar and port. These scroll away with the page.
   Disk is the server folder's size, counted in the background once a minute (#18). */
function updateHeader(s) {
  const head = document.getElementById("head"), controls = document.getElementById("controls");
  if (!head || !controls) return;
  const size = folderSize(s.name), m = state.machine;
  const sig = JSON.stringify([s.name, s.state, s.online, s.max_players, s.result, s.enabled, s.type, s.mc, s.jar, s.port, s.icon, s.ended, stuckFor(s), s.state === "active" ? Math.round((s.memory || 0) / 5e7) : 0,
    size == null ? null : Math.round(size / 5e7), m ? Math.round(m.disk_free / 1e9) : null]);
  if (head.dataset.sig === sig) return;  // unchanged: leave the DOM alone so clicks are not lost
  head.dataset.sig = sig;
  const busy = ["activating", "deactivating"].includes(s.state);
  const up = s.state === "active";
  /* one figure in the stats line: a quiet label, then the value */
  const stat = (label, value, title) => h("span", { class: "stat", title }, h("span", { class: "muted" }, label), " ", value);
  head.replaceChildren(
    /* top row: icon, name, Players button (narrow screens only) */
    srvIcon(s),
    h("h1", { class: "srv-name" }, s.name),
    /* The Players button (narrow screens) shows how many are on, "3 / 20", once the server has said (maintainer, 2026-12-07). */
    playersBtn(s),
    /* second row, under the name: memory and disk, with the state at the right end */
    h("div", { class: "srv-stats small" },
      stat("RAM", up && s.memory ? fmtBytes(s.memory) : "–", up ? "Memory the server is using now" : "Shown while the server runs"),
      stat("Disk", fmtBytes(size), size == null ? "Counting how much room the server's folder takes…" :
        `The server's folder takes ${fmtBytes(size)}` + (m ? `. ${fmtBytes(m.disk_free)} left on the disk.` : ".") + " Backups are not counted here."),
      /* The state only, the same at every width: the player count is on the Players button and the players card. */
      h("span", { class: "badge " + s.state }, h("span", { class: "dot " + s.state }), up ? "running" : s.state)));
  /* Start at boot is a sudo action and stays one: the page only shows the state (#48). The command to change it
     is in the Help box. These two are plain indicators, not buttons. */
  const boot = h("span", { class: "status-chip" }, h("span", { class: "dot " + (s.enabled ? "active" : "inactive") }), "AutoStart ", s.enabled ? "On" : "Off");
  /* The Proxy indicator comes back with "behind local proxy" (#50) (maintainer, 2026-12-07: hidden until then, not a dead "Off"). */
  const bits = [kindText(s)];
  /* Later: when Geyser/Floodgate is on, its version goes here too (comes with the Geyser work). */
  bits.push(portText(s));
  controls.replaceChildren(
    h("div", { class: "row" },
      h("button", { class: "btn primary", disabled: up || busy, onclick: () => serverAction(s.name, "start") }, "Start"),
      h("button", { class: "btn", disabled: !up && !busy, onclick: () => serverAction(s.name, "restart") }, "Restart"),
      h("button", { class: "btn danger", disabled: !up && !busy, onclick: () => serverAction(s.name, "stop") }, "Stop"),
      h("span", { class: "status-stack" }, boot)),
    h("div", { class: "muted small srv-jar" }, bits.join(" · ")));
  const end = endNote(s);
  if (end) controls.append(end);
  if (stuckFor(s)) controls.append(h("div", { class: "note warn" }, `Still starting after ${stuckFor(s)} minutes, which is longer than usual. `,
    h("a", { href: `#/s/${s.name}/console` }, "The console shows where it is"), ". At 5 minutes it is stopped and not tried again."));
  /* A start that timed out is not retried (#96): say so in words, not as systemd's "timeout". */
  if (s.state === "failed" && s.result === "timeout") controls.append(h("div", { class: "note warn" }, "It did not finish starting within 5 minutes, so it was stopped and not tried again. ",
    h("a", { href: `#/s/${s.name}/console` }, "The last run shows where it stopped"), ". Two mods that clash can hang a server like this: see the Mods tab."));
  else if (s.state === "failed" && s.result) controls.append(h("div", { class: "note warn" }, `Last run failed (${s.result}). `, h("a", { href: `#/s/${s.name}/console` }, "Show what happened in the console"), ". Mods that cannot work together are listed on the Mods tab."));
  fitConsole();  // the header can change height (the failed note), which moves the console
}

/* "3 / 20", or null while it isn't known (stopped, just started, or the server doesn't answer status pings). */
const playerCount = (s) => s.online == null ? null : `${s.online}${s.max_players ? " / " + s.max_players : ""}`;
function playersBtn(s, onclick = () => togglePlayers()) {
  const n = playerCount(s);
  /* Primary-styled (and pinstriped in the Christmas theme): it shows something and takes you somewhere (maintainer, 2026-12-07). */
  const b = iconBtn("players", n || "Players", { id: "playersbtn", class: "btn small primary icon-btn players-btn", "aria-expanded": String(playersOpen()), "aria-controls": "players", onclick });
  if (n) { b.setAttribute("aria-label", `Players: ${s.online} on now${s.max_players ? " of " + s.max_players : ""}`); b.title = b.getAttribute("aria-label"); }
  return b;
}

/* How the last run ended (#48), shown while the server is stopped. Only a clean exit says the world was saved:
   a forced stop or an error code says it may not be. A failed run has its own note below, so it gets none here. */
function endNote(s) {
  if (s.state !== "inactive" || !s.ended) return null;
  if (s.ended === "clean") return h("div", { class: "muted small srv-ended" }, "Last run stopped cleanly. The world was saved.");
  const how = s.ended.startsWith("signal:") ? `was forced to stop (signal ${s.ended.slice(7)})` : `exited with error code ${s.ended.slice(5)}`;
  return h("div", { class: "note warn" }, `The last run ${how}, so the world may not be fully saved. `,
    h("a", { href: `#/s/${s.name}/console` }, "Its last lines are in the console"), ".");
}
/* Whole minutes a server has been starting, from 2 minutes on (maintainer, 2026-12-07); 0 before that or when it isn't starting. */
const stuckFor = (s) => s.starting_for != null && s.starting_for >= 120 ? Math.floor(s.starting_for / 60) : 0;

async function serverAction(name, action) {
  if (action === "start" || action === "restart") {  // caution tape: say what is wrong before a start that will probably fail
    try {
      /* "bad" ones, plus a mod carried twice: only a warning on the Mods tab, but it can hang the start (#96) */
      const bad = (await api("GET", `/api/instances/${name}/modcheck`)).filter((p) => p.level === "bad" || p.kind === "bundled");
      const head = bad.some((p) => p.level === "bad") ? "will probably not start" : "may hang while starting";
      if (bad.length && !confirm(`${name} ${head}:\n\n${bad.slice(0, 4).map((p) => "• " + p.text).join("\n")}\n\nStart it anyway?`)) return;
    } catch { /* the check is a courtesy: never stand in the way */ }
  }
  try { await api("POST", `/api/instances/${name}/action`, { action }); toast(`${action} requested`); setTimeout(refreshServers, 700); } catch (e) { toast(e.message, true); }
}

/* ---------- console ---------- */
/* Colour by what kind of line it is. The words stay in the line (ERROR, WARN), so colour is never the only clue. */
function lineClass(t) {
  if (/\/(ERROR|FATAL)\]|\bFATAL\b/.test(t)) return "err";
  if (/\/WARN\]|\bWARN\b/.test(t)) return "warn";  // the level the game gave the line wins over words inside it
  if (/^\s+at [\w$.]+\(|^Caused by:|Exception\b|Incompatible mods|Mod resolution failed|Crash/.test(t)) return "err";
  if (/\]: <[^>]+> /.test(t)) return "chat";
  if (/ (joined|left) the game|lost connection/.test(t)) return "join";
  if (/^(Started|Stopped|Stopping|Starting|Succeeded|Deactivated|Consumed)\b|^MCS@|systemd/.test(t)) return "dim";
  return "";
}

/* The command that reports the tick rate, which differs by server type. Who is online and the whitelist are in the
   players panel, so the console chips leave them out. From memory, not checked against each version: Paper has its own
   "tps"; vanilla and Fabric have "tick query" from Minecraft 1.20.3 on, and nothing before. */
function tickCommand(s) {
  if (s.type === "paper" || s.type === "folia") return "tps";
  if (s.proxy) return null;  /* Velocity has no tick rate: it passes players along, it runs no world */
  const [major, minor = 0, patch = 0] = String(s.mc || "").split(".").map((n) => parseInt(n, 10) || 0);
  const newEnough = major > 1 || (major === 1 && (minor > 20 || (minor === 20 && patch >= 3)));  // year versions (26.1) count
  return s.type && newEnough ? "tick query" : null;
}

/* ---------- the console shows one run at a time (#101) ----------
   Each start of the server is a new run, and the console starts clean with it. When the server starts again (by hand,
   or by itself after a crash) the page sees the new run and opens the console afresh. "Last run" shows the end of the
   run before, so the crash that caused an automatic restart is one click away. */
function reopenConsole(s) {
  const body = document.getElementById("tabbody");
  if (!body || state.tab !== "console") return;
  stopStreams(); body.replaceChildren(); tabConsole(body, s);
}
/* From the crash notice: go to the server's console with the last run open. */
function showLastRun(name) {
  state.openLast = name;
  const hash = `#/s/${encodeURIComponent(name)}/console`;
  if (location.hash === hash) reopenConsole(liveServer(name)); else location.hash = hash;
}
/* The crash notice for this run, if there is one, is done with once the last run has been looked at. */
function lastRunSeen(s) {
  const n = noticeUi.list.find((x) => x.server === s.name && x.id.startsWith("crash:"));
  if (n) { dismiss(n.id); refreshNotices(); }
}

function tabConsole(body, s) {
  state.consoleRun = s.run || "";
  const log = h("div", { class: "console", tabindex: "0", role: "log", "aria-label": "Server console" });
  /* Above the console: when this run started, and the Last run button. Tinted, with a word, after a crash restart. */
  const crashed = s.restarts > 0 && isUp(s);
  const lastBox = h("div", { class: "lastrun", hidden: true });
  const lastBtn = h("button", { class: "btn small" + (crashed ? " warn-btn" : ""), disabled: !s.has_last_run, "aria-expanded": "false",
    title: s.has_last_run ? "The end of the run before this one" : "There is no earlier run to show yet" }, crashed ? "Last run (crashed)" : "Last run");
  async function toggleLast(open = lastBox.hidden) {
    lastBtn.setAttribute("aria-expanded", String(open));
    lastBox.hidden = !open;
    if (!open) { fitConsole(); return; }
    lastBox.replaceChildren(h("p", { class: "muted small" }, "Loading…"));
    try {
      const r = await api("GET", `/api/instances/${encodeURIComponent(s.name)}/lastrun`);
      const pre = h("div", { class: "console last", tabindex: "0", role: "log", "aria-label": "The last run's console" },
        ...(r.lines.length ? r.lines.map((t) => h("span", { class: "cl " + lineClass(t) }, t + "\n")) : [h("span", { class: "cl dim" }, "Nothing was kept from that run. The journal may have been cleared, or this machine keeps it only until a restart.\n")]));
      lastBox.replaceChildren(h("div", { class: "row" }, h("span", { class: "muted small grow" }, (r.started ? `The run before, started ${fmtTime(r.started)}` : "The run before") + (r.lines.length ? `: its last ${r.lines.length} lines` : "")),
        h("button", { class: "btn small", onclick: () => toggleLast(false) }, "Close")), pre);
      pre.scrollTop = pre.scrollHeight;
      lastRunSeen(s);
    } catch (e) { lastBox.replaceChildren(h("p", { class: "note warn" }, e.message)); }
    fitConsole();
  }
  lastBtn.addEventListener("click", () => toggleLast());
  const bar = h("div", { class: "row con-bar" }, h("span", { class: "muted small grow" }, s.run_started ? `This run started ${fmtTime(s.run_started)}` : ""), lastBtn);
  const input = h("input", { type: "text", placeholder: "Type a command, e.g. list, say hi, op <name>", "aria-label": "Console command", autocomplete: "off", maxlength: "1000" });
  const hist = []; let hi = 0;
  async function send(text) {
    if (!text.trim()) return;
    hist.push(text); hi = hist.length;
    try { await api("POST", `/api/instances/${s.name}/command`, { command: text }); } catch (e) { toast(e.message, true); }
  }
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp" && hi > 0) { input.value = hist[--hi]; e.preventDefault(); }
    if (e.key === "ArrowDown") { input.value = hi < hist.length - 1 ? hist[++hi] : ""; hi = Math.min(hi, hist.length); e.preventDefault(); }
  });
  body.append(h("div", { class: "card" }, bar, lastBox, log,
    h("form", { class: "cmd", onsubmit: (e) => { e.preventDefault(); send(input.value); input.value = ""; } }, input, h("button", { class: "btn primary", type: "submit" }, "Send")),
    h("div", { class: "chips" },
      /* these two are always safe, so a click sends them */
      ["save-all", tickCommand(s)].filter(Boolean).map((c) => h("button", { class: "btn small", onclick: () => send(c) }, c)),
      /* these need a value or a second look: a click puts them in the box, and Send (or Enter) runs them */
      [tickCommand(s) === "tick query" ? "tick rate 20" : null, "say ", "time set day", "weather clear", "gamerule "].filter(Boolean).map((c) =>
        h("button", { class: "btn small fill-chip", title: "Puts this in the command box", onclick: () => { input.value = c; input.focus(); input.setSelectionRange(c.length, c.length); } },
          c.trim(), h("span", { "aria-hidden": "true" }, " …"))))));
  const es = new EventSource(`/api/instances/${encodeURIComponent(s.name)}/console?n=300`);
  state.es = es;
  let lines = 0;
  es.onmessage = (ev) => {
    const stick = log.scrollTop + log.clientHeight >= log.scrollHeight - 40;
    log.append(h("span", { class: "cl " + lineClass(ev.data) }, ev.data + "\n"));
    if (++lines > 2500) { log.firstChild.remove(); lines--; }
    if (stick) log.scrollTop = log.scrollHeight;
  };
  es.onerror = () => { if (es.readyState === EventSource.CLOSED) log.append(document.createTextNode("[console disconnected]\n")); };
  fitConsole();
  if (state.openLast === s.name) { state.openLast = null; if (s.has_last_run) toggleLast(true); }
}

/* On wide, tall windows (where the footer is pinned, see style.css) the console grows to fill the window down to the
   footer. Below 700 pixels tall (page pixels, after Windows scaling and browser zoom) the footer goes back to the end
   of the page and the console keeps its usual size. */
const PINNED = window.matchMedia("(min-width: 1101px) and (min-height: 700px)");
function fitConsole() {
  const log = document.querySelector("#tabbody .console:not(.last)");
  if (!log) return;
  log.style.height = "";
  if (!PINNED.matches) return;
  const card = log.closest(".card"), foot = document.querySelector(".foot");
  const top = log.getBoundingClientRect().top + window.scrollY;  // where the console starts on the page
  const below = card.getBoundingClientRect().bottom - log.getBoundingClientRect().bottom;  // command box and chips under it
  const room = window.innerHeight - top - below - (foot ? foot.offsetHeight : 0) - 16;
  log.style.height = Math.max(160, room) + "px";  // never smaller than about eight lines
}
window.addEventListener("resize", fitConsole);

/* ---------- times ---------- */
/* Every time is shown on the server computer's clock, with its zone named (#19): backups run on the server's
   clock, and someone using the page through a tunnel from elsewhere would otherwise see their own. t is seconds
   since 1970, or a date text that carries its offset. */
function fmtTime(t) {
  const d = typeof t === "number" ? new Date(t * 1000) : new Date(t);
  if (isNaN(d)) return String(t);
  const tz = state.settings.tz || {};
  const parts = { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" };
  if (tz.name) {
    try { return d.toLocaleString(undefined, { ...parts, timeZone: tz.name, timeZoneName: "short" }); } catch { /* a name this browser doesn't know */ }
  }
  if (typeof tz.offset !== "number") return d.toLocaleString(undefined, { ...parts, timeZoneName: "short" });
  /* No zone name: move the time by the server's offset and show it as plain clock time, then the zone's letters.
     The offset is today's, so a date on the other side of a summer time change can be an hour off. */
  const shifted = new Date(d.getTime() + tz.offset * 60000);
  return `${shifted.toLocaleString(undefined, { ...parts, timeZone: "UTC" })} ${tz.abbr || "server time"}`;
}
/* The zone's short name for labels, such as "MST". */
function zoneWord() {
  const tz = state.settings.tz || {};
  if (tz.name) {
    try {
      const p = new Intl.DateTimeFormat(undefined, { timeZone: tz.name, timeZoneName: "short" }).formatToParts(new Date());
      return (p.find((x) => x.type === "timeZoneName") || {}).value || tz.abbr || "";
    } catch { /* fall through */ }
  }
  return tz.abbr || "";
}

/* ---------- settings ---------- */
/* server.properties, laid out in cards by what a setting is for (#15). Each group shows only the keys this server's
   file has (they change between Minecraft versions); everything else is under "Advanced". */
const PROP_GROUPS = {
  identity: ["motd", "level-name", "server-port"],
  /* What strangers can see, even if they cannot join: folded, with a caution line. */
  visibility: ["enable-status", "hide-online-players", "enable-query", "enable-legacy-status",
    "status-contact-details"],
  pack: ["resource-pack", "resource-pack-sha1", "resource-pack-id", "require-resource-pack", "resource-pack-prompt"],
  world: ["difficulty", "gamemode", "force-gamemode", "hardcore", "allow-flight", "spawn-protection", "max-world-size",
    "op-permission-level",
    /* Older versions only: Minecraft 1.21.9 made these game rules, so newer files do not have them. */
    "allow-nether", "spawn-monsters", "spawn-animals", "spawn-npcs", "enable-command-block"],
  /* Read only when a world is made: data packs and experiments have to be chosen before the first start (#33, #53). */
  newworld: ["level-seed", "level-type", "generator-settings", "generate-structures", "initial-enabled-packs", "initial-disabled-packs"],
  performance: ["view-distance", "simulation-distance", "pause-when-empty-seconds", "network-compression-threshold",
    "region-file-compression", "entity-broadcast-range-percentage"],
  /* Proxies and addresses (#50). online-mode stays here: a fold opens by itself when a value in it is not the safe one. */
  network: ["online-mode", "accepts-transfers", "prevent-proxy-connections", "server-ip", "query.port", "rate-limit",
    "key-rotation-period-seconds"],
  /* Shown in the players panel, not on the Settings tab: the whitelist on its Whitelist tab, the rest on its Settings tab. */
  whitelist: ["white-list", "enforce-whitelist"],
  players: ["max-players", "pvp", "player-idle-timeout", "enforce-secure-profile",  // enforce-secure-profile: who may join
    "allowed-connection-ids"],  // 26.4: one plain list for now; ids per player, with the whitelist, can come later
};
/* Minecraft 26.4 (in pre-release as this is written) adds allowed-connection-ids, enable-legacy-status,
   key-rotation-period-seconds and status-contact-details. Like every key here, each shows only once the server's
   own file has it, so older versions look the same as before. */

/* The safe choice for a private server. When a setting differs, a quiet label says so; nothing is forced. */
const PROP_SUGGEST = { "online-mode": "true", "white-list": "true", "enforce-whitelist": "true", "enforce-secure-profile": "true",
  "hide-online-players": "true", "enable-status": "true", "enable-query": "false" };

/* What each setting does (#87). desc is one line under the box; more goes in a "More" fold under it.
   Written for this page (the Minecraft Wiki's text is CC BY-NC-SA, which cannot be copied into an AGPL project).
   min/max: limits for a number box. options: a dropdown, as values or [value, words] pairs. */
const PROP_INFO = {
  /* identity */
  "motd": {
    desc: "The line under the server's name in the players' server list.",
    more: "Keep it under about 59 characters, or the list may show an error. Colour codes (§) work.",
  },
  "level-name": { desc: "The world folder. A name with no folder behind it makes a new world on the next start." },
  "server-port": {
    desc: "The port players connect to. Each server on this computer needs its own.",
    min: 1,
    max: 65534,
    more: "Players outside your home reach it only if the router forwards this port to this computer.",
  },
  /* visibility */
  "enable-status": {
    desc: "Shows the server as online in the server list. Off looks offline, but players can still join.",
    more: "Behind a proxy, leave this on: the proxy asks the server for its version this way.",
  },
  "hide-online-players": { desc: "Keeps the names of who is online out of the server list." },
  "enable-query": { desc: "Tells query tools who is online, and more, on its own port. Off unless you use one." },
  "query.port": { desc: "The port query answers on (UDP), when it is on.", min: 1, max: 65534 },
  "enable-legacy-status": {
    desc: "Answers the server list of very old game versions (before 1.7). Off looks offline to them.",
    more: "Only matters while enable-status is on. Players on newer versions are not affected either way.",
  },
  "status-contact-details": {
    desc: "A way to reach you, sent with the server's status. Anyone who can see the server can read it.",
    more: "The game itself does not show it: it is for people and tools that come across the server and want to tell "
      + "you something, such as a problem. Leave it blank, or use an address you are happy to make public.",
  },
  /* resource pack */
  "resource-pack": {
    desc: "A web address the game downloads the pack from.",
    more: "Uploading a pack here is not supported yet.",
  },
  "resource-pack-sha1": { desc: "The pack's SHA-1 fingerprint, so the game can check it got the right file." },
  "resource-pack-id": { desc: "An ID (UUID) that tells this pack apart from others. Optional." },
  "require-resource-pack": { desc: "Players who say no to the pack are disconnected." },
  "resource-pack-prompt": { desc: "Your own message on the \"use this pack?\" screen. Blank uses the game's." },
  /* world rules */
  "difficulty": {
    desc: "How hard mobs hit and how hunger bites. Peaceful has no hostile mobs.",
    options: ["peaceful", "easy", "normal", "hard"],
  },
  "gamemode": { desc: "The game mode players start in.", options: ["survival", "creative", "adventure", "spectator"] },
  "force-gamemode": { desc: "Puts everyone back in that game mode each time they join." },
  "hardcore": { desc: "One life: a player who dies can only watch." },
  "allow-flight": {
    desc: "Lets players fly in survival with a flying mod. Off kicks anyone who floats too long.",
    more: "On makes griefing easier. It does nothing in creative, where flying is normal.",
  },
  "spawn-protection": {
    desc: "Only operators can build this close to spawn, in blocks. 0 turns it off.",
    min: 0,
    more: "1 protects a 3 × 3 square, 2 a 5 × 5, and so on. With no operators, nothing is protected.",
  },
  "max-world-size": { desc: "How far from the centre the world border can go, in blocks.", min: 1, max: 29999984 },
  "allow-nether": { desc: "Nether portals work. Off keeps everyone in the Overworld and the End." },
  "spawn-monsters": { desc: "Hostile mobs spawn. Peaceful difficulty has none either way." },
  "spawn-animals": { desc: "Animals spawn." },
  "spawn-npcs": { desc: "Villagers spawn." },
  "enable-command-block": {
    desc: "Command blocks run. Only operators can place or change them.",
    more: "A command block runs commands with an operator's power, so a mistake in one affects the whole server.",
  },
  "enforce-secure-profile": {
    desc: "Only players whose chat Mojang has signed can join, so their messages can be reported.",
    more: "Off lets players without signed chat join. Their messages cannot be reported, and the game warns players about it.",
  },
  "op-permission-level": {
    desc: "The level /op gives a new operator by default. Each level includes the ones before it.",
    more: "Each operator's own level is kept in ops.json, so you can keep 4 for yourself and hand out less.",
    options: [["1", "1: build in spawn protection"], ["2", "2: cheats and command blocks"], ["3", "3: kick, ban and op players"], ["4", "4: everything, even /stop"]],
  },
  /* new world */
  "level-seed": {
    desc: "The seed for a new world. Blank picks one at random.",
    more: "Changing it does not change a world that exists. To use it, make a backup, then delete the world folder in Files and start the server.",
  },
  "level-type": {
    desc: "The shape of a new world.",
    options: [["minecraft:normal", "normal"], ["minecraft:flat", "flat"], ["minecraft:large_biomes", "large biomes"], ["minecraft:amplified", "amplified"], ["minecraft:single_biome_surface", "single biome"]],
  },
  "generator-settings": { desc: "Extra settings for flat and single-biome worlds. Leave {} for the others." },
  "generate-structures": {
    desc: "Villages, temples and other structures in new land. A few small ones appear anyway.",
  },
  "initial-enabled-packs": {
    desc: "Data packs and experiments to switch on in a new world, separated by commas.",
    more: "For example vanilla,trade_rebalance. A list to pick from is coming (#33, #53).",
  },
  "initial-disabled-packs": { desc: "Data packs to leave off in a new world, separated by commas." },
  /* performance */
  "view-distance": {
    desc: "How far around each player the world is sent, in chunks. Lower is lighter on the server.",
    min: 3,
    max: 32,
  },
  "simulation-distance": {
    desc: "How far around each player mobs, crops and redstone keep moving, in chunks.",
    min: 3,
    max: 32,
  },
  "pause-when-empty-seconds": {
    desc: "With nobody online this many seconds, the game pauses to save CPU. -1 never pauses.",
    more: "While paused nothing grows, moves or happens in the world.",
  },
  "network-compression-threshold": {
    desc: "Messages this big (bytes) or bigger are compressed. -1 turns compression off.",
    min: -1,
    more: "Lower saves bandwidth and costs CPU. 0 compresses everything. Below 64 or above about 1500 rarely helps.",
  },
  "region-file-compression": {
    desc: "How the world is packed on disk. Only chunks saved from now on change.",
    options: ["deflate", "lz4", "none"],
    more: "deflate is the game's default and the smallest. lz4 is faster and bigger. none is the biggest.",
  },
  "entity-broadcast-range-percentage": {
    desc: "How far away mobs and items are shown, as a percentage of normal. Lower is lighter.",
    min: 10,
    max: 1000,
  },
  /* networking and proxies */
  "online-mode": {
    desc: "Checks every player with Mojang. Off lets anyone join under any name, an operator's too.",
    more: "Turn it off only behind a proxy that does the checking for you, or on a network with no internet.",
  },
  "accepts-transfers": { desc: "Lets another server send players here with /transfer. Not needed behind Velocity: leave off." },
  "prevent-proxy-connections": {
    desc: "Kicks players whose network is not the one Mojang saw them on, such as a VPN.",
  },
  "server-ip": { desc: "Which of this computer's addresses to listen on. Blank means all of them, the usual choice." },
  "rate-limit": { desc: "Kicks a player who floods the server with messages. 0 turns it off.", min: 0 },
  "key-rotation-period-seconds": {
    desc: "How often (seconds) the server makes a new key for encrypting new connections. 0: one per connection.",
    min: 0,
    more: "The game's default is 60. 0 costs a little more work for each player who joins.",
  },
  /* players panel */
  "white-list": {
    desc: "Only players on the list can join.",
    more: "Operators can always join.",
  },
  "enforce-whitelist": { desc: "Kicks a player when they are taken off the list." },
  "max-players": { desc: "How many players can be on at once.", min: 0 },
  "pvp": { desc: "Players can hurt each other." },
  "player-idle-timeout": { desc: "Kicks players who do nothing for this many minutes. 0 never kicks.", min: 0 },
  "allowed-connection-ids": {
    desc: "Only players who put one of these ids and an @ in front of the address can see or join. Blank: anyone.",
    more: "Separate ids with commas. With friends here, players add the server as friends@ and then the usual address. "
      + "Without it the server looks offline to everyone, operators too. An id is not a password: it can be passed on, "
      + "and it says nothing about who the player is. Use the whitelist for that.",
  },
  /* advanced */
  "broadcast-console-to-ops": { desc: "Operators in the game see what console commands print." },
  "broadcast-rcon-to-ops": { desc: "Operators in the game see what RCON commands print." },
  "chat-spam-threshold-seconds": {
    desc: "Kicks players who send chat messages too fast. Higher allows more; 0 never kicks.",
    min: 0,
  },
  "command-spam-threshold-seconds": {
    desc: "Kicks players who send commands too fast. Higher allows more; 0 never kicks.",
    min: 0,
  },
  "bug-report-link": { desc: "A web address for the pause menu's bug report link. Blank leaves the link out." },
  "enable-code-of-conduct": {
    desc: "Shows players a code of conduct from the codeofconduct folder.",
    more: "One text file per language, named like en_us.txt.",
  },
  "enable-jmx-monitoring": { desc: "Lets Java monitoring tools (JMX) read tick times. Needs Java arguments as well." },
  "function-permission-level": {
    desc: "The power level data pack functions run with.",
    options: [["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"]],
  },
  "log-ips": { desc: "Players' IP addresses appear in the console and logs." },
  "max-chained-neighbor-updates": {
    desc: "A cap on chain reactions of block updates, against lag machines. Negative removes it.",
  },
  "max-tick-time": {
    desc: "A tick longer than this (milliseconds) stops the server as frozen. -1 never does.",
    min: -1,
  },
  "sync-chunk-writes": { desc: "Waits for each chunk to reach the disk. Safer after a crash, a little slower." },
  "text-filtering-config": { desc: "Chat filtering used by Realms. Leave alone." },
  "text-filtering-version": { desc: "Chat filtering used by Realms. Leave alone." },
  "status-heartbeat-interval": {
    desc: "How often the management server checks in with its clients. 0 is off.",
    min: 0,
  },
  "use-native-transport": { desc: "Uses Linux's faster networking. Leave on." },
};

/* Which file a settings form reads and saves. server.properties for a game server; velocity.toml for a proxy. */
const PROPS_FILE = { list: "properties", route: "properties", groups: PROP_GROUPS, info: PROP_INFO, suggest: PROP_SUGGEST,
  locked: "Set on the server with MCSrcon.", label: (k) => k, pending: "game settings changed" };

/* ---------- a Velocity proxy's settings (velocity.toml) ----------
   Laid out in velocity.toml's own sections, under the file's own names. Only these can be changed here, each on its own
   line, so Velocity's comments stay; everything else is changed in the file itself. The servers behind the proxy and
   forwarding come with "behind local proxy" (#89). */
const VELO_GROUPS = {
  general: ["bind", "motd", "online-mode", "force-key-authentication", "prevent-client-proxy-connections",
    "enable-player-address-logging", "announce-forge"],
  /* In the players panel, not on the Settings tab */
  players: ["show-max-players", "kick-existing-players", "sample-players-in-ping"],
  advanced: ["advanced.login-ratelimit", "advanced.connection-timeout", "advanced.read-timeout",
    "advanced.compression-threshold", "advanced.failover-on-unexpected-server-disconnect", "advanced.log-player-connections",
    "advanced.log-command-executions", "advanced.show-ping-requests", "advanced.accepts-transfers",
    "advanced.haproxy-protocol", "advanced.tcp-fast-open"],
  query: ["query.enabled", "query.port", "query.show-plugins"],
  ping: ["ping-passthrough.version", "ping-passthrough.players", "ping-passthrough.description",
    "ping-passthrough.favicon", "ping-passthrough.modinfo"],
};
const VELO_SUGGEST = { "online-mode": "true", "force-key-authentication": "true", "query.enabled": "false",
  "advanced.haproxy-protocol": "false" };
/* Written for this page, from what each setting does (not copied from Velocity's comments). */
const VELO_INFO = {
  "bind": {
    desc: "The address and port players connect to. 0.0.0.0 means every network this computer is on.",
    more: "The proxy is the door: it usually keeps 25565, Minecraft's own port, and the game servers move to other ports behind it. Players outside your home reach it only if the router forwards this port to this computer.",
  },
  "motd": {
    desc: "The line under the server's name in the players' server list.",
    more: "Velocity reads it as MiniMessage, for example <green>Welcome</green> or <#09add3>a colour by its code. § colour codes don't work here.",
  },
  "online-mode": {
    desc: "Checks every player's account with Mojang. Leave on.",
    more: "Off, anyone can join as any name, including an operator's, and the servers behind the proxy believe whatever it tells them.",
  },
  "force-key-authentication": { desc: "Requires the chat signing keys newer clients send. Leave on." },
  "prevent-client-proxy-connections": {
    desc: "Turns away players whose connection comes from somewhere other than where they signed in to Mojang.",
    more: "Stops some VPNs and account sharing. It is a weak check, and it can turn away honest players on some mobile networks.",
  },
  "enable-player-address-logging": { desc: "Writes players' IP addresses in the log. Off writes a placeholder instead." },
  "announce-forge": { desc: "Tells the server list this network runs Forge mods. For modded networks only." },
  "show-max-players": {
    desc: "The player limit the server list shows. Velocity itself has no limit: each server behind it keeps its own.",
    min: 0,
  },
  "kick-existing-players": { desc: "When someone joins with a name that is already on, the one already on is disconnected." },
  "sample-players-in-ping": { desc: "Shows a few names of players who are on, when someone points at the player count in the server list." },
  "advanced.login-ratelimit": { desc: "Milliseconds a player must wait between joins. 0 is no wait.", min: 0 },
  "advanced.connection-timeout": { desc: "Milliseconds to wait when connecting to a server behind the proxy.", min: 0 },
  "advanced.read-timeout": { desc: "Milliseconds of silence before a connection counts as lost.", min: 0 },
  "advanced.compression-threshold": {
    desc: "Packets larger than this many bytes are compressed. -1 turns compression off.",
    min: -1,
    more: "The servers behind a proxy on this computer can turn compression off (their network-compression-threshold = -1): the proxy does it once, for the trip to the player.",
  },
  "advanced.failover-on-unexpected-server-disconnect": { desc: "When a server drops a player without a reason, sends them to another server instead of disconnecting them." },
  "advanced.log-player-connections": { desc: "Writes joins, server switches and leaves in the log." },
  "advanced.log-command-executions": { desc: "Writes every command players use in the log." },
  "advanced.show-ping-requests": { desc: "Writes every server list ping in the log. Noisy." },
  "advanced.accepts-transfers": { desc: "Lets other servers send players here with the transfer command." },
  "advanced.haproxy-protocol": {
    desc: "Only behind HAProxy or a similar load balancer. Players can't join when it is on without one.",
    more: "On, the proxy trusts the address the load balancer reports for each player. Turn it on only if you set one up.",
  },
  "advanced.tcp-fast-open": { desc: "Makes new connections a little faster on Linux. Leave on." },
  "query.enabled": {
    desc: "Answers query tools: player names, plugins and version, to anyone who asks.",
    more: "Off by default. Server-listing sites use it; nothing else needs it.",
  },
  "query.port": { desc: "The port query answers on (UDP).", min: 1024, max: 65535 },
  "query.show-plugins": { desc: "Includes the proxy's plugins in query answers." },
  "ping-passthrough.version": { desc: "The server list shows the version of the first server players are sent to (the try list), not Velocity's." },
  "ping-passthrough.players": { desc: "The server list shows that server's player count." },
  "ping-passthrough.description": { desc: "The server list shows that server's motd instead of the proxy's." },
  "ping-passthrough.favicon": { desc: "The server list shows that server's icon." },
  "ping-passthrough.modinfo": { desc: "The server list shows that server's mod list. For modpack networks." },
};
const VELO_FILE = { list: "velocity", route: "velocity", groups: VELO_GROUPS, info: VELO_INFO, suggest: VELO_SUGGEST,
  locked: "Velocity's file has something here this page won't change safely: change it in velocity.toml itself.",
  label: (k) => k.split(".").pop(), pending: "proxy settings changed" };

/* The service settings (the instance's conf file), shared by the Settings and Mods & jar tabs.
   Each form saves only its own keys: the server accepts a partial update. */
function serviceFields(info) {
  const c = info.conf;
  const f = {};
  const jarOpts = info.jars.length ? info.jars : [c.SERVER || ""];
  f.SERVER = h("select", { id: "f-SERVER" }, jarOpts.map((j) => h("option", { value: j, selected: j === c.SERVER }, j || "(none)")));
  const jdks = info.jdks.includes(c.JAVA_HOME) ? info.jdks : [c.JAVA_HOME, ...info.jdks].filter(Boolean);
  f.JAVA_HOME = h("select", { id: "f-JAVA_HOME" }, jdks.map((j) => h("option", { value: j, selected: j === c.JAVA_HOME }, j)));
  f.RAM = h("input", { type: "text", id: "f-RAM", value: c.RAM || "" });
  f.TIMER = h("input", { type: "number", id: "f-TIMER", min: "0", max: "300", value: c.TIMER || "10" });
  f.SIGNOFF = h("input", { type: "text", id: "f-SIGNOFF", value: c.SIGNOFF || "" });
  f.SAVEnX = h("input", { type: "text", id: "f-SAVEnX", value: c.SAVEnX || "" });
  f.ARGS = h("textarea", { id: "f-ARGS", spellcheck: "false" }, c.ARGS || "");
  Object.defineProperty(f, "fld", { value: (k, label, hint) => h("div", { class: "field" }, h("label", { for: "f-" + k }, label), f[k], hint ? h("div", { class: "muted small" }, hint) : null) });
  return f;
}
function serviceForm(s, f, keys, label, ...kids) {
  return h("form", { onsubmit: async (e) => {
    e.preventDefault();
    const values = {}; for (const k of keys) values[k] = f[k].value;
    try { await api("PUT", `/api/instances/${s.name}/service`, { values }); markPending(s.name, "server settings changed"); toast("Saved. Restart the server to apply."); refreshServers(); } catch (x) { toast(x.message, true); }
  } }, ...kids, h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit" }, label)));
}

/* server.properties fields: one small form per card, each saving only its own settings.
   Shared by the Settings tab and the players panel. redraw is called when a change affects a warning or suggestion. */
function propKit(s, info, redraw, cfg = PROPS_FILE) {
  const byKey = Object.fromEntries(info[cfg.list].map((p) => [p.key, p]));
  /* A switch's value is its tick; every other box's is its text. Both come out as the text the file holds. */
  const valueOf = (el) => el.type === "checkbox" ? String(el.checked) : el.value;
  const offSafe = (k) => byKey[k] && cfg.suggest[k] && cfg.suggest[k] !== byKey[k].value;
  const words = (v) => v === "true" ? "on" : v === "false" ? "off" : v;
  /* One setting: the name, its box, one line on what it does, and a "More" fold when there is more to say. The four
     always come in that order, so boxes side by side line up (the grid lines them up across a row). */
  function propField(key, inputs) {
    const { value, locked } = byKey[key];
    const meta = cfg.info[key] || {};
    const id = "p-" + key;
    let el, ctl, side = false;  // side: a switch or number box sits to the right of the name, not under it
    if (locked) el = ctl = h("input", { type: "text", id, value, disabled: true });
    else if (value === "true" || value === "false") {
      /* true/false: a switch with the word beside it, so the state is not shown by colour alone */
      const word = h("span", { class: "muted small", "aria-hidden": "true" }, words(value));
      el = h("input", { type: "checkbox", class: "switch", role: "switch", id, checked: value === "true",
        onchange: () => { word.textContent = words(String(el.checked)); } });
      ctl = h("div", { class: "ctl" }, el, word); side = true;
    } else if (meta.options) {
      const opts = meta.options.map((o) => Array.isArray(o) ? o : [o, o]);
      if (!opts.some(([v]) => v === value)) opts.unshift([value, value]);  // a value the list doesn't know is kept, not changed
      el = ctl = h("select", { id }, opts.map(([v, t]) => h("option", { value: v, selected: v === value }, t)));
    } else if (/^-?\d+$/.test(value) || meta.min != null) {
      el = ctl = h("input", { type: "number", class: "num", id, value, min: meta.min, max: meta.max }); side = true;
    } else el = ctl = h("input", { type: "text", id, value });
    el.dataset.orig = value; inputs[key] = el;
    const desc = locked ? cfg.locked : meta.desc;
    const flag = offSafe(key) ? h("span", { class: "flag" }, `⚠ Safe choice: ${words(cfg.suggest[key])}`) : null;
    return h("div", { class: "field prop" + (side ? " beside" : ""), "data-key": key },
      h("label", { for: id }, h("span", { class: "prop-name" }, cfg.label(key)), flag ? " " : null, flag),  // the space lets the flag drop below the name, instead of the name breaking at a hyphen
      h("div", { class: "ctl-cell" }, ctl),
      h("div", { class: "desc muted small" }, desc || ""),
      meta.more ? h("details", { class: "more small" }, h("summary", {}, "More"), h("p", {}, meta.more)) : h("div"));
  }
  const grid = (keys, inputs) => h("div", { class: "grid props" }, keys.filter((k) => byKey[k]).map((k) => propField(k, inputs)));
  function propForm(label, inputs, ...kids) {
    return h("form", { onsubmit: async (e) => {
      e.preventDefault();
      const values = {};
      for (const [k, el] of Object.entries(inputs)) if (valueOf(el) !== el.dataset.orig) values[k] = valueOf(el);
      if (!Object.keys(values).length) return toast("Nothing changed");
      try { await api("PUT", `/api/instances/${s.name}/${cfg.route}`, { values }); for (const k of Object.keys(values)) inputs[k].dataset.orig = values[k]; markPending(s.name, cfg.pending); toast("Saved. Restart the server to apply.");
        /* redraw only when a warning or suggestion depends on what changed, so edits in the other cards are kept */
        if (redraw && Object.keys(values).some((k) => k === "online-mode" || cfg.suggest[k])) setTimeout(redraw, 300); } catch (x) { toast(x.message, true); }
    } }, ...kids, h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit" }, label)));
  }
  const has = (g) => cfg.groups[g].some((k) => byKey[k]);
  const section = (g, title, inputs) => has(g) ? [h("h3", { class: "group" }, title), grid(cfg.groups[g], inputs)] : [];
  /* A folded group. It opens by itself when a setting in it is not the safe choice, so a changed value cannot hide. */
  const fold = (g, title, inputs, open, ...extra) => has(g) ? h("details", { class: "fold", open: open || cfg.groups[g].some(offSafe) },
    h("summary", {}, h("h3", { class: "group inline" }, title)), ...extra, grid(cfg.groups[g], inputs)) : null;
  return { byKey, propField, grid, propForm, has, section, fold };
}

/* A Velocity proxy's Settings tab: velocity.toml's sections, as the file has them. */
function proxySettings(body, s, info) {
  const deleteNote = h("p", { class: "muted small" }, "To delete this server, run ", h("code", { class: "mono" }, `MCSdelete ${s.name}`),
    " on the server computer. It keeps one final backup.");
  const fileNote = h("p", { class: "muted small" }, "Everything else is in velocity.toml, in this server's folder: change it on the server computer (",
    h("code", { class: "mono" }, `MCSbrowse ${s.name}`), ") or upload a new velocity.toml on the Files tab.");
  if (!info.velocity.length) {
    body.append(runNote(s.name), h("div", { class: "card" }, h("h2", {}, "Velocity proxy"),
      h("p", { class: "muted" }, "No velocity.toml yet. It is written when you download the Velocity jar (Mods & jar tab)."), fileNote), deleteNote);
    return;
  }
  const redraw = () => { const b = document.getElementById("tabbody"); if (b && state.tab === "settings") { b.replaceChildren(); tabSettings(b, s); } };
  const { byKey, grid, propForm, has, fold } = propKit(s, info, redraw, VELO_FILE);
  const inputs = {};
  const card = h("div", { class: "card" }, h("h2", {}, "Velocity proxy"),
    propForm("Save proxy settings", inputs,
      has("general") ? grid(VELO_GROUPS.general, inputs) : null,
      fold("advanced", "Advanced", inputs, false),
      fold("query", "Query", inputs, false,
        h("div", { class: "note warn small" }, "⚠ Caution: query tells anyone who asks who is on and what the proxy runs.")),
      fold("ping", "Ping passthrough", inputs, false,
        h("p", { class: "muted small" }, "What the players' server list shows: the proxy's own answer, or parts of the answer from the first server behind it."))),
    fileNote);
  const ch = info.velocity_chain || { servers: [], try: [], notes: [] };
  const mods = info.mods || {};
  /* After a job: remind to restart the server it changed, then draw this tab again. */
  const done = (name, why) => (j) => { if (j && j.state === "done") markPending(name, why); redraw(); };
  const addTo = (name, specs, why) => okToChange(name, why) && startJob(api("POST", `/api/instances/${name}/mods`, { specs, source: "direct", allow_beta: false }), done(name, why));
  const removeAll = (keys, why) => keys.length ? startJob(api("POST", `/api/instances/${s.name}/mods/remove`, { key: keys[0], prune: true }),
    (j) => (j && j.state === "done" && keys.length > 1) ? removeAll(keys.slice(1), why) : done(s.name, why)(j)) : null;
  const copyKey = async (r) => {
    if (!confirm(`Copy the proxy's Floodgate key to ${r.instance}? It replaces ${r.instance}'s own key.`) || !okToChange(r.instance, "Changing the Floodgate key")) return;
    try { await api("POST", `/api/instances/${s.name}/floodgate-key`, { server: r.instance }); markPending(r.instance, "Floodgate key copied"); toast(`Key copied to ${r.instance}`); redraw(); } catch (x) { toast(x.message, true); }
  };

  /* The servers behind it, as the file lists them, matched to servers on this computer by port. Changing the list
     comes with "behind local proxy" (#89). What a server is missing gets a button; nothing is done without one. */
  const row = (r) => h("div", { class: "item" }, h("div", { class: "grow" }, h("strong", {}, r.name), " ",
    ch.try.includes(r.name) ? h("span", { class: "tag" }, `try ${ch.try.indexOf(r.name) + 1}`) : null, " ",
    r.via ? h("span", { class: "tag" }, r.via) : null, " ",
    r.floodgate ? h("span", { class: "tag" }, "Floodgate") : null, " ",
    r.status === false ? h("span", { class: "tag warn" }, "enable-status off") : null,
    h("div", { class: "muted small" }, h("span", { class: "mono" }, r.address), " · ",
      r.instance ? `${r.instance} on this computer${r.mc ? ", " + r.mc : ""}`
        : (r.address.startsWith("127.") || r.address.startsWith("localhost") ? "nothing on this computer uses that port" : "on another computer: Magrathea can't see what it runs"))),
    r.instance && r.fabric && !r.fpl ? h("button", { class: "btn small", onclick: () => addTo(r.instance, ["modrinth:fabricproxy-lite"], "FabricProxy-Lite added") }, "Add FabricProxy-Lite") : null,
    r.instance && ch.floodgate && !r.floodgate ? h("button", { class: "btn small", onclick: () => addTo(r.instance, ["direct:floodgate"], "Floodgate added") }, "Add Floodgate") : null,
    r.instance && ch.floodgate && r.floodgate && ch.key && !r.key_same ? h("button", { class: "btn small primary", onclick: () => copyKey(r) }, "Copy key") : null,
    r.instance ? h("a", { class: "small", href: `#/s/${encodeURIComponent(r.instance)}/settings` }, "Open") : null);
  const behind = h("div", { class: "card" }, h("h2", {}, "Servers behind this proxy"),
    ...ch.notes.map((n) => h("div", { class: "note warn small" }, "⚠ " + n)),
    ch.servers.length ? h("div", { class: "list" }, ch.servers.map(row)) : h("p", { class: "muted" }, "velocity.toml lists none."),
    h("p", { class: "muted small" }, "Read from velocity.toml. Setting servers up behind the proxy from this page comes later."),
    ch.servers.some((r) => r.fabric && !r.fpl) ? h("p", { class: "muted small" }, "FabricProxy-Lite also needs the proxy's forwarding secret in its config. Magrathea will set that up with \"behind local proxy\"; until then, put it in by hand.") : null);

  /* ViaVersion (+ ViaBackwards) on the proxy: players on newer and older versions get in. One copy in the chain. */
  const viaKeys = ["direct:viaversion", "direct:viabackwards"].filter((k) => mods[k]);
  const listed = (keys) => keys.length ? h("div", { class: "list" }, keys.map((k) => h("div", { class: "item" }, h("div", { class: "grow" }, h("strong", {}, mods[k].title), " ",
    h("span", { class: "muted small" }, `${mods[k].version} · from ${mods[k].site || "its maker"}`))))) : null;
  const othersHave = ch.servers.filter((r) => r.via).map((r) => r.name);
  const via = h("div", { class: "card" }, h("h2", {}, "Players on other versions"),
    h("p", {}, "ViaVersion lets players on newer Minecraft versions join, and ViaBackwards older ones. On the proxy, one copy covers every server behind it."),
    ch.via && !mods["direct:viaversion"] ? h("p", { class: "muted small" }, `This proxy has ${ch.via}, put in another way (Mods & jar tab).`) : null,
    listed(viaKeys),
    othersHave.length && !viaKeys.length ? h("div", { class: "note warn small" }, `⚠ ${othersHave.join(", ")} already ${othersHave.length > 1 ? "have" : "has"} ViaVersion. Keep one copy in the chain, on the proxy.`) : null,
    h("div", { class: "row end" }, viaKeys.length
      ? h("button", { class: "btn danger", onclick: () => confirm("Remove ViaVersion and ViaBackwards from this proxy?") && okToChange(s.name, "Removing ViaVersion") && removeAll(viaKeys, "ViaVersion removed") }, "Remove ViaVersion")
      : h("button", { class: "btn primary", onclick: () => addTo(s.name, ["direct:viaversion", "direct:viabackwards"], "ViaVersion added") }, "Add ViaVersion + ViaBackwards")),
    h("p", { class: "muted small" }, "From the ViaVersion team's own GitHub releases, checked against their sha256. Updates come with \"Check for updates\" on the Mods & jar tab, where \"Allow test builds\" lets their test builds in when a new Minecraft is out."));

  /* Geyser + Floodgate on the proxy: Bedrock players (phones, tablets, consoles). Floodgate also goes on every server
     behind it, with the proxy's key: the buttons for that are in the servers card. */
  const bedKeys = ["direct:geyser", "direct:floodgate"].filter((k) => mods[k]);
  const bedrock = h("div", { class: "card" }, h("h2", {}, "Bedrock players"),
    h("p", {}, "Geyser lets Bedrock players join (phones, tablets, consoles). Floodgate lets them in without a Java account."),
    (ch.geyser || ch.floodgate) && !bedKeys.length ? h("p", { class: "muted small" }, "This proxy has Geyser or Floodgate, put in another way (Mods & jar tab).") : null,
    listed(bedKeys),
    ch.floodgate && !ch.key ? h("div", { class: "note small" }, "Start the proxy once: Floodgate makes its key on the first start. Then copy the key to each server behind the proxy (in the card below).") : null,
    h("div", { class: "note warn small" }, "⚠ Caution: Bedrock players connect on another port, UDP 19132 by default. For players outside your home, the router must forward that port (UDP, not TCP) to this computer. Bedrock players who haven't linked a Java account get a name starting with a dot (.), so they can't take a Java player's name; on the whitelist they have a Floodgate id (it starts 00000000-0000-0000-). A linked account joins as its Java player."),
    h("div", { class: "row end" }, bedKeys.length
      ? h("button", { class: "btn danger", onclick: () => confirm("Remove Geyser and Floodgate from this proxy? Their settings folders stay.") && okToChange(s.name, "Removing Geyser") && removeAll(bedKeys, "Geyser removed") }, "Remove Geyser + Floodgate")
      : h("button", { class: "btn primary", onclick: () => addTo(s.name, ["direct:geyser", "direct:floodgate"], "Geyser added") }, "Add Geyser + Floodgate")),
    h("p", { class: "muted small" }, "From GeyserMC's own downloads, checked against their sha256. Geyser has many settings of its own: they are in its config.yml in the proxy's plugins folder (Files tab or MCSbrowse)."));
  const onlineOff = byKey["online-mode"] && byKey["online-mode"].value === "false";
  const onlineNote = onlineOff ? h("div", { class: "note warn" }, "online-mode is off: the proxy does not check players against Mojang, so anyone can join as any name, and the servers behind it believe the proxy. Use this only on purpose.") : null;
  body.append(...[runNote(s.name), onlineNote, card, via, bedrock, behind, deleteNote].filter(Boolean));
}

async function tabSettings(body, s) {
  let info;
  try { info = await api("GET", `/api/instances/${s.name}`); } catch (e) { body.append(h("p", { class: "err" }, e.message)); return; }
  if (info.proxy) return proxySettings(body, s, info);
  const { byKey, grid, propForm, has, section, fold } = propKit(s, info, () => { const b = document.getElementById("tabbody"); if (b && state.tab === "settings") { b.replaceChildren(); tabSettings(b, s); } });
  if (!info.properties.length) {
    body.append(runNote(s.name), h("div", { class: "card" }, h("h2", {}, "Game server"), h("p", { class: "muted" }, "No server.properties yet. It is created on first run.")));
    return;
  }
  const card = (title, label, inputs, ...kids) => kids.some(Boolean) ? h("div", { class: "card" }, h("h2", {}, title), propForm(label, inputs, ...kids)) : null;

  /* Card 1: what the server is called, what strangers can see, and the resource pack. */
  const mainIn = {};
  const mainCard = card("Server", "Save server settings", mainIn,
    ...section("identity", "Identity", mainIn),
    has("identity") ? h("p", { class: "muted small" }, "The picture in the players' server list is server-icon.png (64 × 64) in the server's folder.") : null,
    fold("visibility", "Visibility", mainIn, false,
      h("div", { class: "note warn small" }, "⚠ Caution: these decide what strangers can see about this server, even if they cannot join.")),
    fold("pack", "Resource pack", mainIn, false));

  /* Card 2: the rules of the world, and what is read only when a world is made (folded once a world exists). */
  const worldIn = {};
  const hasWorld = !!(info.detected && info.detected.world_mc);
  const worldCard = card("World", "Save world settings", worldIn,
    fold("newworld", "New world only", worldIn, !hasWorld,
      h("p", { class: "muted small" }, "These are read only when a world is made. Changing them does not change a world that already exists.")),
    ...section("world", "World rules", worldIn));

  /* Card 3 */
  const perfIn = {};
  const perfCard = card("Performance", "Save performance settings", perfIn, has("performance") ? grid(PROP_GROUPS.performance, perfIn) : null);

  /* Card 4: proxies, and everything else in the file. Remote control (RCON, management server) gets a note, not fields. */
  const grouped = new Set(Object.values(PROP_GROUPS).flat());
  const restKeys = info.properties.filter((p) => !grouped.has(p.key) && !p.locked).map((p) => p.key);
  const remoteCount = info.properties.filter((p) => p.locked).length;
  const restIn = {};
  const restGrid = grid(restKeys, restIn);
  const filter = h("input", { type: "text", placeholder: "Filter settings…", "aria-label": "Filter settings" });
  filter.addEventListener("input", () => {
    const q = filter.value.toLowerCase();
    for (const d of restGrid.children) d.classList.toggle("hidden", !d.dataset.key.includes(q));
  });
  const advanced = restKeys.length || remoteCount ? h("details", { class: "fold" },
    h("summary", {}, h("h3", { class: "group inline" }, "Advanced"), h("span", { class: "muted small" }, ` ${restKeys.length} more in server.properties`)),
    remoteCount ? h("p", { class: "muted small" }, "RCON and the management server are allowed on the server computer with ", h("code", { class: "mono" }, "MCSrcon"), ", and their settings are changed there. They are not shown here.") : null,
    restKeys.length ? h("div", { class: "field" }, filter) : null, restGrid) : null;
  const netIn = {};
  /* Bedrock players (Geyser + Floodgate) and a Velocity proxy: only places in the layout for now, not hooked up.
     Later, ticking one sets it up and shows its few settings here (Geyser - Floodgate and Velocity milestones). */
  const coming = (id, name, desc) => h("div", { class: "field prop beside" },
    h("label", { for: id }, name, h("span", { class: "tag" }, "coming")),
    h("div", { class: "ctl-cell" }, h("div", { class: "ctl" }, h("input", { type: "checkbox", class: "switch", role: "switch", id, disabled: true }),
      h("span", { class: "muted small", "aria-hidden": "true" }, "off"))),
    h("div", { class: "desc muted small" }, desc + " Not ready yet: this switch does nothing."),
    h("div"));
  const proxies = h("div", { class: "grid props" },
    coming("geyser-soon", "Bedrock players (Geyser + Floodgate)", "Lets phone, tablet and console players join."),
    coming("velocity-soon", "Behind a Velocity proxy", "Sets this server up to sit behind a Velocity proxy on this computer."));
  const netCard = card("Networking and advanced", "Save these settings", netIn,
    fold("network", "Networking and proxies", netIn, false), proxies, advanced);
  Object.assign(netIn, restIn);  // one form, one Save button for both folds

  const onlineOff = byKey["online-mode"] && byKey["online-mode"].value === "false";
  /* online-mode off where nothing else checks logins (#50): the next start turns it back on, unless the operator
     allowed it on the server computer, the same way as RCON. Behind a proxy (127.0.0.1 + forwarding) it is fine. */
  const off = info.offline;
  const onlineNote = !onlineOff ? null
    : off && !off.allowed ? h("div", { class: "note warn" }, `online-mode is false, but ${off.why}, so anyone could join as any name, including an operator's. The next start turns online-mode back on. Put the server behind a Velocity proxy, or allow it on the server computer: `, h("code", { class: "mono" }, `sudo MCSrcon enable ${s.name} offline`), ".")
    : off ? h("div", { class: "note warn" }, `⚠ online-mode is false and ${off.why}: anyone who can reach this server can join as any name, including an operator's. Allowed on the server computer with MCSrcon.`)
    : h("div", { class: "note" }, "online-mode is false: this server listens only on 127.0.0.1 and takes logins from its proxy, which checks players against Mojang.");
  // No delete button on purpose (#1): deleting is done on the server computer, where it asks for the name typed.
  const deleteNote = h("p", { class: "muted small" }, "To delete this server, run ", h("code", { class: "mono" }, `MCSdelete ${s.name}`),
    " on the server computer. It keeps one final backup.");
  body.append(...[runNote(s.name), onlineNote, mainCard, worldCard, perfCard, netCard, deleteNote].filter(Boolean));
}

/* ---------- players panel: on the right of a server's page on wide screens, a panel from the players button on narrow ones ----------
   Three tabs that share one place: Online (who is on now; #54 step 3, later), Whitelist (look a player up, see their
   skin, then add; the list with faces and Remove) and Settings (player limits and the shutdown messages). */
const PLAYER_TABS = [["online", "Online"], ["whitelist", "Whitelist"], ["settings", "Settings"]];
async function fillPlayers(s) {
  const panel = document.getElementById("players");
  if (!panel) return;
  const close = h("button", { class: "btn small players-close", onclick: () => togglePlayers(false, true) }, "Close");
  /* The title carries the same icon as the players button, and how many are on now ("3 / 20") once it is known. */
  const count = h("span", { class: "pcount muted" });
  const top = h("div", { class: "row" }, h("h2", { class: "grow ptitle" }, icon("players"), "Players", count), close);
  panel.replaceChildren(top, h("p", { class: "muted small" }, "Loading…"));
  let info;
  try { info = await api("GET", `/api/instances/${s.name}`); } catch (e) { panel.replaceChildren(top, h("p", { class: "err" }, e.message)); return; }
  if (panel.dataset.server !== s.name) return;  // another server was picked while this one loaded
  if (info.proxy) {
    /* The few player settings Velocity has. Whitelists and operators are on the game servers behind it. */
    const pk = propKit(s, info, null, VELO_FILE), pIn = {};
    panel.replaceChildren(top, h("p", { class: "muted small" }, "A Velocity proxy passes players on to the game servers behind it. Whitelists and operators are set on those servers."),
      pk.has("players") ? pk.propForm("Save player settings", pIn, h("h3", { class: "group" }, "Players"), pk.grid(VELO_GROUPS.players, pIn)) : null);
    return;
  }
  const { grid, propForm, has } = propKit(s, info);
  const playIn = {};
  const limits = has("players") ? propForm("Save player settings", playIn, h("h3", { class: "group" }, "Player rules"), grid(PROP_GROUPS.players, playIn)) : null;
  const f = serviceFields(info);
  const shut = serviceForm(s, f, ["TIMER", "SIGNOFF", "SAVEnX"], "Save shutdown messages",
    h("h3", { class: "group" }, "When the server shuts down"),
    f.fld("TIMER", "Warning (seconds)"), f.fld("SIGNOFF", "Warning message", "@TIMER@ becomes the seconds"), f.fld("SAVEnX", "Goodbye message"));
  const pages = {
    online: h("div", {}, h("p", { class: "muted small" }, "Who is online will show here once the server can report it.")),
    whitelist: whitelistPage(s, info, count),
    settings: h("div", {}, ...[limits, shut].filter(Boolean)),
  };
  const pick = panel.dataset.tab && pages[panel.dataset.tab] ? panel.dataset.tab : "whitelist";
  const tabs = h("div", { class: "tabs ptabs", role: "tablist", "aria-label": "Players" });
  const show = (id, focus) => {
    panel.dataset.tab = id;
    for (const b of tabs.children) { const on = b.dataset.id === id; b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1; if (on && focus) b.focus(); }
    for (const [k, el] of Object.entries(pages)) el.hidden = k !== id;
  };
  PLAYER_TABS.forEach(([id, label], i) => tabs.append(h("button", { class: "tab", role: "tab", id: `ptab-${id}`, "aria-controls": `ppage-${id}`, "data-id": id,
    onclick: () => show(id),
    /* arrow keys move between tabs, as screen reader users expect from a tab list */
    onkeydown: (e) => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d) { e.preventDefault(); show(PLAYER_TABS[(i + d + PLAYER_TABS.length) % PLAYER_TABS.length][0], true); } } }, label)));
  for (const [k, el] of Object.entries(pages)) { el.id = `ppage-${k}`; el.setAttribute("role", "tabpanel"); el.setAttribute("aria-labelledby", `ptab-${k}`); }
  panel.replaceChildren(h("div", { class: "phead" }, top, tabs), ...Object.values(pages));  // the heading and tabs stay at the top while the panel scrolls
  show(pick);
}

/* The Whitelist tab. Adding is two steps on purpose (#54): look the player up, see their skin, name and UUID, and
   only then add. A name typed wrong, or a name that looks like someone else's, shows up as a stranger's skin. */
function whitelistPage(s, info, count) {
  const page = h("div", {});
  const status = h("p", { class: "muted small" });
  /* The whitelist switches (white-list, enforce-whitelist) live here and nowhere else. Saving one redraws the line
     above, through propKit's redraw (it fires for settings that have a suggested value). */
  const wlIn = {}, wlKit = propKit(s, info, () => loadList());
  const switches = PROP_GROUPS.whitelist && wlKit.has("whitelist") ? wlKit.propForm("Save whitelist settings", wlIn, wlKit.grid(PROP_GROUPS.whitelist, wlIn)) : null;
  const list = h("ul", { class: "plist", "aria-label": "On the whitelist" }, h("li", { class: "muted small" }, "Loading…"));
  const query = h("input", { type: "text", maxlength: "36", placeholder: "Name or UUID", "aria-label": "Minecraft name or UUID", autocomplete: "off", spellcheck: "false" });
  const found = h("div", { class: "found", "aria-live": "polite" });
  const lookup = h("form", { class: "row", onsubmit: async (e) => {
    e.preventDefault();
    const q = query.value.trim();
    if (!q) return;
    found.replaceChildren(h("p", { class: "muted small" }, "Looking up…"));
    try { showFound(await api("GET", `/api/instances/${s.name}/players/lookup?q=${encodeURIComponent(q)}`)); } catch (x) { found.replaceChildren(h("p", { class: "err small" }, x.message)); }
  } }, h("div", { class: "grow" }, query), h("button", { class: "btn primary", type: "submit" }, "Look up"));

  function showFound(p) {
    const op = h("input", { type: "checkbox", id: "pop", checked: p.op });
    const fig = h("div", { class: "skinfig" });
    if (p.skin) drawSkin(fig, p.skin, p.slim, p.name);
    else fig.append(h("p", { class: "muted small" }, p.off ? "Skins are turned off in Magrathea's settings." : p.online_mode ? "No skin to show: this player uses a default skin, or Mojang could not be reached." : "No skin: online-mode is off, so players are not checked with Mojang."));
    const add = h("button", { class: "btn primary", type: "button", onclick: async () => {
      add.disabled = true;
      try {
        const r = await api("POST", `/api/instances/${s.name}/players`, { name: p.name, op: op.checked, uuid: p.uuid });
        toast(r.live ? `Added ${r.name} through the server console. It is live now.` : `Added ${r.name}.`);
        query.value = ""; found.replaceChildren(); setTimeout(loadList, r.live ? 1200 : 0);  // a running server writes its file a moment later
      } catch (x) { toast(x.message, true); add.disabled = false; }
    } }, p.listed ? `Update ${p.name}` : `Add ${p.name}`);
    found.replaceChildren(h("div", { class: "bubble" },
      fig,
      h("div", { class: "pname" }, p.name),
      h("div", { class: "uuid small" }, p.uuid),
      p.listed || p.op ? h("p", { class: "small" }, `Already ${p.listed ? "on the whitelist" : ""}${p.listed && p.op ? " and " : ""}${p.op ? "an operator" : ""}.`) : null,
      p.online_mode ? null : h("div", { class: "note warn small" }, "online-mode is off: this UUID is made from the name, and anyone can join with this name."),
      h("p", { class: "muted small" }, "A skin can be copied, so it is a check, not proof. The UUID is what identifies the account."),
      h("div", { class: "field" }, h("label", { for: "pop" }, op, " Operator")),
      h("div", { class: "row end" }, h("button", { class: "btn", type: "button", onclick: () => { found.replaceChildren(); query.focus(); } }, "Cancel"), add)));
    add.focus();
  }

  async function loadList() {
    let r;
    try { r = await api("GET", `/api/instances/${s.name}/players`); } catch (x) { list.replaceChildren(h("li", { class: "err small" }, x.message)); return; }
    showCount(r);
    /* What the whitelist does right now goes in the white-list switch's own description; the line above the
       switches is only used when this server's file has no white-list key to show. */
    const said = r.whitelist ? "On: only these players can join. Leave it on unless you know why."
      : "Off: anyone can join. This list does nothing until it is turned back on.";
    const desc = switches && switches.querySelector('[data-key="white-list"] .desc');
    if (desc) { desc.textContent = said; status.hidden = true; } else status.textContent = "The whitelist is " + said.charAt(0).toLowerCase() + said.slice(1);
    if (!r.players.length) { list.replaceChildren(h("li", { class: "muted small" }, "Nobody yet.")); return; }
    const faces = [];
    list.replaceChildren(...r.players.map((p) => {
      const face = h("span", { class: "face" });
      if (r.online_mode) faces.push([face, p]);
      return h("li", { class: "prow" }, face,
        h("span", { class: "grow pinfo" }, h("span", { class: "pname" }, p.name || "(no name)"), " ", p.op ? h("span", { class: "badge small" }, "Op") : null, p.listed ? null : h("span", { class: "muted small" }, " not on the whitelist"),
          h("span", { class: "uuid small" }, p.uuid)),
        h("button", { class: "btn small danger", "aria-label": `Remove ${p.name}`, onclick: () => removePlayer(p) }, "Remove"));
    }));
    /* Faces come one at a time after the list is up, so a slow answer from Mojang never holds up the list. */
    for (const [face, p] of faces) {
      if (!face.isConnected) return;
      try { const sk = await api("GET", `/api/skins/${p.uuid}`); if (sk.off) return; if (sk.skin) drawFace(face, sk.skin, p.name); } catch { /* the name is still there */ }
    }
  }

  function showCount(r) {
    const on = r.online != null;
    count.textContent = on ? `${r.online}${r.max ? " / " + r.max : ""}` : "";
    count.title = on ? `${r.online} on now${r.max ? ", room for " + r.max : ""}` : "";
    count.setAttribute("aria-label", count.title);
  }
  /* The count is asked for again every 30 seconds while this panel is on the page. */
  const tick = setInterval(async () => {
    if (!page.isConnected) { clearInterval(tick); return; }
    try { showCount(await api("GET", `/api/instances/${s.name}/players`)); } catch { /* keep the last number */ }
  }, 30000);

  async function removePlayer(p) {
    if (!confirm(`Remove ${p.name} from the whitelist${p.op ? " and the operator list" : ""}? They will not be able to join.`)) return;
    try { const r = await api("POST", `/api/instances/${s.name}/players/remove`, { uuid: p.uuid }); toast(r.live ? `Removed ${r.name} through the server console.` : `Removed ${r.name}.`); setTimeout(loadList, r.live ? 1200 : 0); } catch (x) { toast(x.message, true); }
  }

  page.append(...[status, switches, lookup, found].filter(Boolean), h("h3", { class: "group" }, "On the list"), list);
  loadList();
  return page;
}

/* Skins are drawn here from the 64 x 64 skin picture, part by part, so the page needs nothing from outside.
   Each body part is a rectangle in the picture (the layout Minecraft uses); the outer layer (hat, jacket, sleeves,
   trousers) is drawn on top of the base layer. Old 64 x 32 skins have no left arm or leg: the right ones are mirrored. */
function skinImage(src) {
  return new Promise((ok, bad) => { const img = new Image(); img.onload = () => ok(img); img.onerror = bad; img.src = src; });
}
function skinCanvas(w, hgt, scale, label) {
  const c = h("canvas", { width: w * scale, height: hgt * scale, role: "img", "aria-label": label });
  const ctx = c.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  return [c, ctx];
}
function part(ctx, img, scale, sx, sy, w, hgt, dx, dy, mirror) {
  ctx.save();
  if (mirror) { ctx.translate((dx + w) * scale, dy * scale); ctx.scale(-1, 1); ctx.drawImage(img, sx, sy, w, hgt, 0, 0, w * scale, hgt * scale); }
  else ctx.drawImage(img, sx, sy, w, hgt, dx * scale, dy * scale, w * scale, hgt * scale);
  ctx.restore();
}
async function drawFace(box, src, name) {
  let img; try { img = await skinImage(src); } catch { return; }
  const [c, ctx] = skinCanvas(8, 8, 4, `${name}'s face`);
  part(ctx, img, 4, 8, 8, 8, 8, 0, 0); part(ctx, img, 4, 40, 8, 8, 8, 0, 0);
  box.replaceChildren(c);
}
async function drawSkin(box, src, slim, name) {
  let img; try { img = await skinImage(src); } catch { box.append(h("p", { class: "muted small" }, "The skin picture could not be read.")); return; }
  const old = img.height === 32, aw = slim ? 3 : 4, sc = 5;
  /* one limb: its picture's corner (ox, oy), width w; front or back face of it */
  const limb = (ctx, ox, oy, w, back, dx, dy, mirror) => part(ctx, img, sc, back ? ox + 8 + w : ox + 4, oy + 4, w, 12, dx, dy, mirror);
  const view = (back) => {
    const [c, ctx] = skinCanvas(16, 32, sc, `${name}'s skin, ${back ? "back" : "front"}`);
    const L = 4 - aw, R = 12;  // where the arms go: the arm on the viewer's left, and on the right
    for (const layer of [0, 1]) {
      const o = layer * 16;  // the outer layer sits 16 rows below the base one (or, for the head, 32 columns across)
      part(ctx, img, sc, (back ? 24 : 8) + layer * 32, 8, 8, 8, 4, 0);  // head (old skins have the hat layer too)
      if (old && layer) break;  // ...but nothing else on the outer layer
      part(ctx, img, sc, back ? 32 : 20, 20 + o, 8, 12, 4, 8);  // body
      /* right arm/leg: corner (40,16)/(0,16), outer layer 16 lower. Left: (32,48)/(16,48), outer (48,48)/(0,48). */
      const rArm = [40, 16 + o], rLeg = [0, 16 + o];
      const lArm = old ? rArm : layer ? [48, 48] : [32, 48], lLeg = old ? rLeg : layer ? [0, 48] : [16, 48];
      if (!back) {  // facing us: their right is on our left
        limb(ctx, ...rArm, aw, false, L, 8); limb(ctx, ...lArm, aw, false, R, 8, old);
        limb(ctx, ...rLeg, 4, false, 4, 20); limb(ctx, ...lLeg, 4, false, 8, 20, old);
      } else {
        limb(ctx, ...lArm, aw, true, L, 8, old); limb(ctx, ...rArm, aw, true, R, 8);
        limb(ctx, ...lLeg, 4, true, 4, 20, old); limb(ctx, ...rLeg, 4, true, 8, 20);
      }
    }
    return c;
  };
  box.replaceChildren(view(false), view(true));
}
const playersOpen = () => !!document.querySelector(".shell.players-open");
function togglePlayers(open = !playersOpen(), refocus = false) {
  const shell = document.querySelector(".shell"), btn = document.getElementById("playersbtn");
  if (!shell) return;
  shell.classList.toggle("players-open", open);
  if (btn) btn.setAttribute("aria-expanded", String(open));
  if (open) { const first = document.querySelector("#players input") || document.querySelector("#players button"); if (first) first.focus(); }
  else if (refocus && btn) btn.focus();
}

/* ---------- jobs ---------- */
/* A job's box sits at the bottom of the page. On a phone it covers too much, so after a moment it folds into the
   notices button (it fades towards it) and shows there as a line with "Show the log". A failed job unfolds again. */
const narrowScreen = () => window.matchMedia("(max-width: 800px)").matches;
function jobNotices() {
  return state.jobs.filter((r) => r.folded).map((r) => ({ id: "job:" + r.id, job: r,
    level: r.state === "failed" ? "bad" : r.state === "running" ? "warn" : "info",
    text: `${r.title || "Job"}: ${r.state === "running" ? "working…" : r.state}.` }));
}
function runJob(job, onDone) {
  const dock = h("div", { class: "dock", role: "status" });
  document.body.append(dock);
  const rec = { id: job.id, title: "", state: "running", folded: false };
  rec.fold = () => { rec.folded = true; dock.classList.add("folded"); renderNotices(); };
  rec.unfold = () => { rec.folded = false; dock.classList.remove("folded"); renderNotices(); };
  rec.close = () => { dock.remove(); state.jobs = state.jobs.filter((r) => r !== rec); renderNotices(); };
  state.jobs.push(rec);
  const title = h("strong", {}), stateEl = h("span", { class: "badge" }), log = h("div", { class: "joblog" });
  const close = h("button", { class: "btn small", onclick: rec.close }, "Close");
  const hide = h("button", { class: "btn small narrow-only", onclick: rec.fold }, "Hide");
  dock.append(h("div", { class: "card" }, h("div", { class: "row" }, title, stateEl, h("span", { class: "spacer" }), hide, close), log));
  if (narrowScreen()) setTimeout(() => { if (rec.state === "running" && dock.isConnected) rec.fold(); }, 2500);
  async function tick() {
    let j; try { j = await api("GET", `/api/jobs/${job.id}`); } catch (e) { return e.message === "login required" ? rec.close() : setTimeout(tick, 2000); }
    title.textContent = j.title; stateEl.textContent = j.state; stateEl.className = "badge " + (j.state === "done" ? "active" : j.state === "failed" ? "failed" : "activating");
    log.textContent = j.lines.join("\n"); log.scrollTop = log.scrollHeight;
    const changed = rec.title !== j.title || rec.state !== j.state;
    rec.title = j.title; rec.state = j.state;
    if (j.state === "failed" && rec.folded) rec.unfold();
    else if (changed && rec.folded) renderNotices();
    if (j.state === "running") return setTimeout(tick, 900);
    if (onDone) onDone(j);
    refreshServers();
  }
  tick();
}
async function startJob(promise, onDone) { try { runJob(await promise, onDone); } catch (e) { toast(e.message, true); } }

/* ---------- mods & jar ---------- */
/* Which jar runs, on which Java, with how much memory. Lives with the jar because it changes with it. */
function runtimeForm(s, info) {
  const f = serviceFields(info);
  return serviceForm(s, f, ["SERVER", "JAVA_HOME", "RAM", "ARGS"], "Save runtime settings",
    h("h3", { class: "group" }, "Runtime"),
    h("div", { class: "grid" }, f.fld("SERVER", "Server jar", info.jars.length ? null : "No jar yet. Download one above."), f.fld("JAVA_HOME", "Java", "Newer Minecraft needs newer Java."),
      f.fld("RAM", "Memory", info.proxy ? "A proxy needs little: -Xmx1G -Xms1G is plenty for 120 players (six servers of 20)" : "Keep -Xmx and -Xms equal, e.g. -Xmx4G -Xms4G")),
    h("details", {}, h("summary", {}, "Advanced: Java arguments"), f.fld("ARGS", "Java arguments", "Leave alone unless you know why.")));
}
async function tabMods(body, s) {
  let info;
  try { info = await api("GET", `/api/instances/${s.name}`); } catch (e) { body.append(h("p", { class: "err" }, e.message)); return; }
  const refresh = () => { const b = document.getElementById("tabbody"); if (b && state.tab === "mods") { b.replaceChildren(); tabMods(b, s); } };
  const serverBusy = ["active", "activating", "deactivating"].includes(s.state);
  const isPlugin = PAPERMC.includes(info.loader);
  const noun = isPlugin ? "plugin" : "mod";
  const changed = (reason) => (j) => { if (j && j.state === "done") markPending(s.name, reason); refresh(); };
  body.append(runNote(s.name));

  /* Set once the search card exists (further down): fills in the search box and runs it. */
  let searchFor = null;
  /* A missing mod (#22): the jar names it only by its id, so "Install" asks the site the jar came from what it needs.
     A jar no site knew, or one from a site Magrathea can't ask yet (info.needs_from), gets only "Search". */
  const missingButtons = (p) => {
    if (p.kind !== "missing-dep") return null;
    const tracked = Object.values(info.mods || {}).find((m) => m.file === p.file);
    const canAsk = tracked ? (info.needs_from || []).includes(tracked.source) : !(info.untracked || {})[p.file];
    return h("div", { class: "row" },
      !canAsk ? null : h("button", { class: "btn small primary", title: "Installs what this mod's page on its download site says it needs",
        onclick: () => okToChange(s.name, `Installing what ${p.mod} needs`)
          && startJob(api("POST", `/api/instances/${s.name}/mods/needs`, { file: p.file }), changed(`added what ${p.mod} needs`)) }, "Install what it needs"),
      p.search ? h("button", { class: "btn small", onclick: () => searchFor && searchFor(p.search) }, `Search for ${p.search}`) : null);
  };
  try {
    const probs = await api("GET", `/api/instances/${s.name}/modcheck`);
    if (probs.length) body.append(h("div", { class: "card" }, h("h2", {}, "Problems found"),
      h("p", { class: "muted small" }, "Read from the files in the mods folder, the way the game's loader would, before it starts."),
      h("div", { class: "list" }, probs.map((p) => h("div", { class: "item" }, h("div", { class: "grow" },
        h("div", { class: p.level === "bad" ? "err" : "" }, p.text), p.fix ? h("div", { class: "muted small" }, p.fix) : null, h("div", { class: "muted small mono" }, p.file)),
        missingButtons(p))))));
  } catch { /* no check, no card */ }
  /* server software */
  const found = info.detected || {};
  const recorded = Boolean(info.type && info.mc);
  /* A server with a world or a jar but no record was carried over from somewhere: never start it on "latest". */
  const carried = !recorded && Boolean(found.world_mc || found.has_jar);
  const startType = info.type || found.type || "";
  const startMc = info.mc || found.mc || "";
  const choose = (label) => h("option", { value: "", selected: true, disabled: true }, label);
  /* A folder is a proxy or a game server from the start, so each gets only its own kind of jar. */
  const typeSel = h("select", { "aria-label": "Server type" }, carried && !startType ? choose("Choose a type") : null,
    (info.proxy ? ["velocity"] : ["vanilla", "paper", "folia", "fabric"]).map((t) => h("option", { value: t, selected: t === startType }, t)));
  /* Start on the version this server already runs: picking up "latest" by accident would upgrade the world for good. */
  const verSel = h("select", { "aria-label": info.proxy ? "Velocity version" : "Minecraft version" });
  async function loadVersions() {
    const fill = (list) => verSel.replaceChildren(...[
      carried && !startMc ? choose("Choose a version") : null,
      h("option", { value: "latest" }, "latest"),
      ...(startMc && !list.includes(startMc) ? [startMc] : []).concat(list).map((v) => h("option", { value: v, selected: v === startMc }, v)),
    ].filter(Boolean));
    fill([]);
    try { fill(await api("GET", `/api/versions?type=${typeSel.value || "vanilla"}${testing.checked ? "&experimental=1" : ""}`)); } catch (e) { toast(e.message, true); }
  }
  /* Experimental builds (#27): off every time the tab is drawn, like test builds of mods. For test servers only. */
  const testing = h("input", { type: "checkbox" });
  const testingRow = h("div", {}, h("label", { class: "chip" }, testing, " Experimental builds (test servers only)"),
    h("p", { class: "muted small" }, "Lists snapshots and pre-releases, and lets Paper and Fabric use their test builds. "
      + "Not for a server people play on: they can damage worlds, and ViaVersion and most mods only catch up after a full release."));
  typeSel.addEventListener("change", loadVersions); testing.addEventListener("change", loadVersions); loadVersions();
  /* Plain numbered releases only: for snapshots and the like, say nothing rather than guess. */
  const older = (a, b) => {
    if (![a, b].every((v) => /^\d+(\.\d+)+$/.test(v || ""))) return false;
    const x = a.split(".").map(Number), y = b.split(".").map(Number);
    for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0);
    return false;
  };
  const picked = () => {
    if (!typeSel.value || !verSel.value) { toast("Choose a type and a version first.", true); return false; }
    return !older(verSel.value, found.world_mc) || confirm(`The world was last saved by Minecraft ${found.world_mc}. ${verSel.value} is older, and going backwards can damage it. Continue?`);
  };
  /* Is a newer jar out (#27)? One calm line, filled in when the answer comes. It informs; nothing updates by itself. */
  const newerLine = h("p", { class: "muted small" });
  if (recorded) api("GET", `/api/instances/${s.name}/newer`).then((n) => {
    const bits = [];
    if (n.newer_mc && info.proxy) bits.push(`Velocity ${n.newer_mc} is out (this proxy runs ${n.mc}). Check that your plugins support it before you switch.`);
    else if (n.newer_mc) bits.push(`Minecraft ${n.newer_mc} is out (this server runs ${n.mc}). A world opened in a newer version cannot go back: back up first, and check that your ${isPlugin ? "plugins" : "mods"} and ViaVersion support it.`);
    if (n.newer_build) bits.push(`A newer ${n.type === "fabric" ? "Fabric loader" : `${n.type.charAt(0).toUpperCase() + n.type.slice(1)} build`} for ${n.mc} is out: ${n.newer_build} (this server has ${n.build}). Download ${n.mc} again to get it.`);
    newerLine.textContent = bits.join(" ") || `Up to date: nothing newer than ${n.mc}${n.build ? ` (${n.build})` : ""}.`;
  }).catch(() => { newerLine.textContent = "Could not check for a newer version right now."; });
  const guess = [found.type ? `${found.type} (from the server jar)` : "", found.mc ? `Minecraft ${found.mc} (from ${found.mc_from})` : ""].filter(Boolean).join(", ");
  const jarCard = h("div", { class: "card" }, h("h2", {}, "Server software"),
    recorded ? h("p", { class: "muted" }, `Current: ${info.type} ${info.mc}` + (info.configured ? ` (${info.jar})` : ""), " ",
      info.jar_changed ? h("span", { class: "tag warn", title: "This jar is not the file Magrathea downloaded. If you replaced it yourself, that is fine." }, "changed since checked")
        : hashMark(info.jar_checked, PAPERMC.includes(info.type) ? "PaperMC" : "Mojang"))
      : carried ? h("div", { class: "note warn" }, "Magrathea has no record of what this server runs. " + (guess ? `Its files suggest: ${guess}. Check it, change it if it is wrong, then press Use this.` : "Its files do not say. Choose what it actually runs, then press Use this.") + " That only writes it down: nothing is downloaded.")
        : h("div", { class: "note" }, info.proxy ? "No Velocity jar yet. Download one: the right Java version is chosen for you, and velocity.toml is written with the port you picked."
          : "No server jar yet. Pick a type and version, then download. The right Java version is chosen for you."),
    h("div", { class: "row" }, h("div", { class: "grow" }, typeSel), h("div", { class: "grow" }, verSel),
      carried ? h("button", { class: "btn primary", onclick: () => {
        if (verSel.value === "latest") { toast("Choose the version this server actually runs, not \"latest\".", true); return; }
        if (picked()) startJob(api("POST", `/api/instances/${s.name}/record`, { type: typeSel.value, mc: verSel.value }), refresh);
      } }, "Use this") : null,
      h("button", { class: carried ? "btn" : "btn primary", disabled: serverBusy, title: serverBusy ? "Stop the server first" : false, onclick: () => {
        if (!picked()) return;
        if (info.mods && Object.keys(info.mods).length && !confirm("Changing the Minecraft version can break installed mods. Continue?")) return;
        if (testing.checked && !confirm("Download an experimental build? Back up first: a world opened in a snapshot or pre-release may not open in a release again.")) return;
        startJob(api("POST", `/api/instances/${s.name}/jar`, { type: typeSel.value, mc: verSel.value, experimental: testing.checked }), refresh);
      } }, "Download")),
    testingRow, newerLine,
    h("p", { class: "muted small" }, (info.proxy ? "" : "Forge and NeoForge are not supported yet: their downloads are installers, not server jars. ") + "Stop the server before changing its jar."),
    runtimeForm(s, info));
  body.append(jarCard);

  if (!info.loader) { body.append(h("div", { class: "note" }, recorded ? "Vanilla servers take no mods. Choose Fabric (mods), or Paper or Folia (plugins) above." : `Mod search appears once Magrathea knows what this server runs.`)); return; }

  /* search */
  const forWhat = info.proxy ? "Velocity" : info.mc;  /* a Velocity plugin is not tied to one Minecraft version */
  const q = h("input", { type: "text", placeholder: `Search ${noun}s for ${forWhat}…`, "aria-label": `Search ${noun}s`, maxlength: "100" });
  const src = h("select", { "aria-label": "Source" }, h("option", { value: "modrinth" }, "Modrinth"),
    !isPlugin && state.settings.curseforge_available ? h("option", { value: "curseforge" }, "CurseForge") : null,
    !isPlugin && state.settings.curseforge_available ? h("option", { value: "both" }, "Both") : null);
  const results = h("div", { class: "list" });
  /* Off every time the tab is drawn: test builds are a choice made for this install, not a setting that stays on. */
  const beta = h("input", { type: "checkbox" });
  const betaRow = h("div", {}, h("label", { class: "chip" }, beta, ` Allow test builds (beta and alpha)`),
    h("p", { class: "muted small" }, `Only used when a ${noun} has no finished release${info.proxy ? "" : ` for ${info.mc}`}, for installing and updating. Test builds can crash the server or damage the world: back up first.`));
  /* Plain link-outs to the sites themselves: MCS never embeds or proxies their pages. */
  const mrBrowse = isPlugin ? "https://modrinth.com/plugins" : "https://modrinth.com/mods";
  const mrQuery = "?" + [info.loader ? `g=categories:${encodeURIComponent(info.loader)}` : "", info.mc && !info.proxy ? `v=${encodeURIComponent(info.mc)}` : ""].filter(Boolean).join("&");
  const browseLink = (href, label) => h("a", { class: "btn small", href, target: "_blank", rel: "noopener noreferrer" }, `${label} ↗`);
  const searchCard = h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow" }, `Add ${noun}s`),
    browseLink(mrBrowse + mrQuery, "Browse Modrinth"),
    isPlugin ? null : browseLink("https://www.curseforge.com/minecraft/mc-mods", "Browse CurseForge")),
    h("form", { class: "row", onsubmit: async (e) => {
      e.preventDefault(); if (!q.value.trim()) return;
      results.replaceChildren(h("p", { class: "muted" }, "Searching…"));
      try {
        const rows = await api("GET", `/api/instances/${s.name}/search?q=${encodeURIComponent(q.value)}&source=${src.value}`);
        results.replaceChildren(...(rows.length ? rows.map(resultRow) : [h("p", { class: "muted" }, "Nothing found for this version and loader (client-only mods are hidden).")]));
      } catch (x) { results.replaceChildren(h("p", { class: "err" }, x.message)); }
    } }, h("div", { class: "grow" }, q), src, h("button", { class: "btn primary", type: "submit" }, "Search")),
    betaRow, results, !isPlugin && !state.settings.curseforge_available ? h("p", { class: "muted small" }, "CurseForge search is not available: there is no key. You can still download from their site and upload the jar on the Files tab.") : null);
  function resultRow(r) {
    const installed = Object.entries(info.mods || {}).some(([k, m]) => (m.project === r.id || m.slug === r.id) && !(info.mods_missing || []).includes(k));
    return h("div", { class: "item" }, r.icon ? h("img", { class: "icon", src: r.icon, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }) : h("div", { class: "icon" }),
      h("div", { class: "grow" }, h("div", {}, h("strong", {}, r.title), " ", h("span", { class: "tag" }, r.source)),
        h("div", { class: "muted small" }, r.description), h("div", { class: "muted small" }, `${fmtNum(r.downloads)} downloads`)),
      h("div", { class: "row" }, r.url ? h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", class: "small" }, `View on ${r.source === "modrinth" ? "Modrinth" : "CurseForge"} ↗`) : null,
        h("button", { class: "btn small primary", disabled: installed, onclick: () => okToChange(s.name, `Adding ${r.title}`) && startJob(api("POST", `/api/instances/${s.name}/mods`, { specs: [`${r.source}:${r.id}`], source: r.source, allow_beta: beta.checked }), changed(`${r.title} added`)) }, installed ? "Installed" : "Install")));
  }
  body.append(searchCard);
  searchFor = (text) => { q.value = text; q.form.requestSubmit(); searchCard.scrollIntoView({ behavior: "smooth", block: "start" }); };

  /* installed */
  const mods = Object.entries(info.mods || {}).sort((a, b) => a[1].title.localeCompare(b[1].title));
  const pageUrl = (m) => m.source === "modrinth" ? `https://modrinth.com/project/${m.slug}` : m.source === "direct" ? DIRECT_PAGE[m.project] || null : (m.slug ? `https://www.curseforge.com/minecraft/mc-mods/${m.slug}` : null);
  body.append(h("div", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow" }, `Installed ${noun}s`),
    h("button", { class: "btn small", onclick: () => startJob(api("POST", `/api/instances/${s.name}/mods/update`, { apply: false, allow_beta: beta.checked }), refresh) }, "Check for updates"),
    h("button", { class: "btn small", onclick: () => confirm(beta.checked ? "Install all available updates, including test builds where there is no release?" : "Install all available updates?") && okToChange(s.name, "Updating mods") && startJob(api("POST", `/api/instances/${s.name}/mods/update`, { apply: true, allow_beta: beta.checked }), changed("mods updated")) }, "Update all")),
    mods.length ? h("div", { class: "list" }, mods.map(([key, m]) => h("div", { class: "item" },
      h("div", { class: "grow" }, h("strong", {}, m.title), " ", m.changed ? null : hashMark(m.checked, m.site || SITE[m.source] || m.source), " ",
        m.explicit ? null : h("span", { class: "tag" }, "dependency"), m.uploaded ? h("span", { class: "tag", title: "Put in by hand; recognised by its contents, so it is checked for updates" }, "uploaded") : null,
        m.changed ? h("span", { class: "tag warn", title: "This jar is not the file that passed the check. If you changed or rebuilt it yourself, that is fine." }, "changed since checked") : null,
        (info.mods_missing || []).includes(key) ? h("span", { class: "tag warn", title: "Magrathea has a record of it, but its jar is not in the folder. Install it again from Add, or Remove to forget the record (no file is deleted)." }, "file missing") : null,
        h("div", { class: "muted small" }, `${m.version} · ${m.file}`)),
      m.changed || m.keep ? keepToggle(s, key, m, refresh) : null,
      pageUrl(m) ? h("a", { class: "small", href: pageUrl(m), target: "_blank", rel: "noopener noreferrer" }, "View ↗") : null,
      h("button", { class: "btn small danger", onclick: () => confirm(`Remove ${m.title}? Dependencies nothing else needs are removed too.`) && okToChange(s.name, `Removing ${m.title}`) && startJob(api("POST", `/api/instances/${s.name}/mods/remove`, { key, prune: true }), changed(`${m.title} removed`)) }, "Remove"))))
      : h("p", { class: "muted" }, `No ${noun}s installed through Magrathea yet.`),
    untrackedList(info.untracked)));
}

/* A green tick for a file that matched the hash its site publishes (#37). Nothing at all where there was no hash to
   check (Fabric's server jar, some CurseForge files): unmarked means "not known", not "bad". */
const SITE = { modrinth: "Modrinth", curseforge: "CurseForge" };
/* Add-ons Magrathea downloads from their makers' own sites ("direct" in mcs.json): where to read about them. */
const DIRECT_PAGE = {
  geyser: "https://geysermc.org/download", floodgate: "https://geysermc.org/download",
  viaversion: "https://github.com/ViaVersion/ViaVersion/releases", viabackwards: "https://github.com/ViaVersion/ViaBackwards/releases",
};
function hashMark(algo, site) {
  if (!algo) return null;
  return h("span", { class: "hash-ok", title: `Matched the ${algo} checksum ${site} publishes for this file` }, "✓", h("span", { class: "sr-only" }, " checksum matched"));
}
/* Updates replace a jar the operator changed, which is the safe default. Keeping it is their informed choice. */
function keepToggle(s, key, m, refresh) {
  const box = h("input", { type: "checkbox", checked: Boolean(m.keep) });
  box.addEventListener("change", () => {
    const keep = box.checked;
    if (keep && !confirm(`Keep your version of ${m.title}? Updates will skip it, security fixes included, until you turn this off.`)) { box.checked = false; return; }
    startJob(api("POST", `/api/instances/${s.name}/mods/keep`, { key, keep }), refresh); /* only mcs.json changes: no restart */
  });
  return h("label", { class: "chip small", title: "Off: the next update replaces this jar with the published release." }, box, " Keep my version");
}

/* Jars put in by hand that the last update check could not match to a download site. Calm on purpose: a jar the
   operator built or changed themselves is a normal thing to have; it just can't be checked for updates. */
const LINK_LABEL = { homepage: "Homepage", sources: "Source", issues: "Issues" };
function untrackedList(untracked) {
  const rows = Object.entries(untracked || {}).sort((a, b) => a[0].localeCompare(b[0]));
  if (!rows.length) return null;
  return h("div", {}, h("h3", { class: "group" }, "Not tracked for updates"),
    h("div", { class: "list" }, rows.map(([file, u]) => h("div", { class: "item" },
      h("div", { class: "grow" }, h("span", { class: "mono" }, file), h("div", { class: "muted small" }, u.note)),
      ...Object.entries(u.links || {}).filter(([, url]) => /^https?:\/\//.test(url)).map(([kind, url]) =>
        h("a", { class: "small", href: url, target: "_blank", rel: "noopener noreferrer", title: `${url} (from inside the jar)` }, `${LINK_LABEL[kind] || kind} ↗`))))));
}

/* ---------- logs: a placeholder. Reading old logs and crash reports needs server-side work first. ---------- */
function tabLogs(body) {
  body.append(h("div", { class: "note" }, h("strong", {}, "Under construction. "),
    "This tab will show the server's past logs and crash reports. For now, the Console tab shows the live log."));
}

/* ---------- files ---------- */
const FILE_REASON = { mods: "mod files changed", plugins: "plugin files changed", config: "config files changed", root: "files in the server folder changed" };
async function tabFiles(body, s) {
  let files;
  try { files = await api("GET", `/api/instances/${s.name}/files`); } catch (e) { body.append(h("p", { class: "err" }, e.message)); return; }
  const refresh = () => { const b = document.getElementById("tabbody"); if (b && state.tab === "files") { b.replaceChildren(); tabFiles(b, s); } };
  /* A proxy takes plugins, its jar and velocity.toml (a file with exactly that name). */
  const dests = s.proxy ? [["plugins", "Plugins"], ["root", "Server jar or velocity.toml"]] : [["mods", "Mods"], ["plugins", "Plugins"], ["config", "Config"], ["root", "Server jar"]];
  const dest = h("select", { "aria-label": "Upload to" }, dests.map(([v, l]) => h("option", { value: v }, l)));
  const pick = h("input", { type: "file", multiple: true, "aria-label": "Files to upload" });
  const prog = h("progress", { max: "100", value: "0", class: "hidden" });
  function upload(file) {
    return new Promise((resolve) => {
      const x = new XMLHttpRequest();
      x.open("PUT", `/api/instances/${encodeURIComponent(s.name)}/upload?dir=${dest.value}&name=${encodeURIComponent(file.name)}`);
      x.setRequestHeader("X-MCS", "1");
      x.upload.onprogress = (e) => { prog.classList.remove("hidden"); prog.value = e.lengthComputable ? (e.loaded / e.total) * 100 : 0; };
      x.onload = () => { let m = ""; try { m = JSON.parse(x.responseText).error; } catch { /* ok */ } if (x.status === 200) toast(`Uploaded ${file.name}`); else toast(`${file.name}: ${m || x.status}`, true); resolve(); };
      x.onerror = () => { toast(`${file.name}: upload failed`, true); resolve(); };
      x.send(file);
    });
  }
  const form = h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    if (!pick.files.length || !okToChange(s.name, "Changing files")) return;
    for (const f of pick.files) await upload(f);
    markPending(s.name, FILE_REASON[dest.value]);
    prog.classList.add("hidden"); refresh(); refreshServers();
  } }, h("h2", {}, "Upload"), h("div", { class: "row" }, h("div", {}, dest), h("div", { class: "grow" }, pick), h("button", { class: "btn primary", type: "submit" }, "Upload")), prog,
    h("p", { class: "muted small" }, "Jars are code that runs on your server. Only upload files from sources you trust. “Check for updates” on the Mods & jar tab looks uploaded jars up by their contents and tracks the ones it recognises."));
  body.append(runNote(s.name));
  body.append(form);
  const group = (key, title, canDelete) => h("div", { class: "card" }, h("h2", {}, title),
    files[key].length ? h("div", { class: "list" }, files[key].map((f) => h("div", { class: "item" }, h("div", { class: "grow" }, f.name, " ", f.managed ? h("span", { class: "tag" }, "managed") : null), h("span", { class: "muted small" }, fmtBytes(f.size)),
      canDelete ? h("button", { class: "btn small danger", onclick: async () => { if (!confirm(`Delete ${f.name}?`) || !okToChange(s.name, `Deleting ${f.name}`)) return; try { await api("DELETE", `/api/instances/${s.name}/files?dir=${key}&name=${encodeURIComponent(f.name)}`); markPending(s.name, FILE_REASON[key]); refresh(); } catch (e) { toast(e.message, true); } } }, "Delete") : null)))
      : h("p", { class: "muted" }, "Nothing here."));
  body.append(...(s.proxy ? [group("root", "Server jars and velocity.toml", false), group("plugins", "plugins/", true)]
    : [group("root", "Server jars", false), group("mods", "mods/", true), group("plugins", "plugins/", true), group("config", "config/", true)]));
}

/* ---------- backups ---------- */
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const KIND_LABEL = { clean: "safe copy", live: "quick copy (taken while running)", prerestore: "saved just before a restore" };
async function tabBackups(body, s) {
  let list, sched, off;
  try {
    [list, sched, off] = await Promise.all([api("GET", `/api/instances/${s.name}/backups`), api("GET", `/api/instances/${s.name}/backup-schedule`), api("GET", "/api/offbox")]);
  } catch (e) { body.append(h("p", { class: "err" }, e.message)); return; }
  const refresh = () => { refreshNotices(); const b = document.getElementById("tabbody"); if (b && state.tab === "backups") { b.replaceChildren(); tabBackups(b, s); } };
  const cfg = sched.config, st = sched.state || {};

  /* schedule */
  const on = h("input", { type: "checkbox", id: "bk-on", checked: cfg.enabled });
  const time = h("input", { type: "time", value: cfg.time, "aria-label": "Backup time", required: true });
  const days = DAY_NAMES.map((d, i) => h("label", { class: "chip" }, h("input", { type: "checkbox", checked: cfg.days.includes(i), "data-day": String(i) }), " " + d));
  const keep = h("input", { type: "number", min: "1", max: "60", value: String(cfg.keep), "aria-label": "Backups to keep" });
  const weekly = h("input", { type: "number", min: "0", max: "52", value: String(cfg.keep_weekly), "aria-label": "Weekly backups to keep" });
  const warn = h("input", { type: "number", min: "0", max: "30", value: String(cfg.warn_minutes), "aria-label": "Warning minutes" });
  const newest = list.find((b) => b.kind === "clean");
  const est = h("p", { class: "muted small" });
  const updateEst = () => {
    const n = (Number(keep.value) || 0) + (Number(weekly.value) || 0);
    est.textContent = newest
      ? `Each backup is about ${fmtBytes(newest.size)}, so this keeps about ${n} of them: roughly ${fmtBytes(newest.size * n)} of disk (a growing world takes more).`
      : "Once the first backup exists, this shows how much disk the settings will use.";
  };
  keep.addEventListener("input", updateEst); weekly.addEventListener("input", updateEst); updateEst();
  const downNote = st.last_downtime ? `Last time the server was down for about ${Math.max(1, Math.round(st.last_downtime / 60))} minute(s).` : "The server is usually down for a few minutes.";
  const lastLine = st.last_status
    ? h("p", { class: "small " + (st.last_status === "failed" ? "err" : "muted") },
      `Last scheduled backup: ${st.last_status}${st.last_time ? " (" + fmtTime(st.last_time) + ")" : ""}. ${st.last_message || ""}`)
    : h("p", { class: "muted small" }, "No scheduled backup has run yet.");
  const skippedNote = (st.last_skipped || []).length
    ? h("p", { class: "note warn" }, "Not backed up (links or special files): " + st.last_skipped.join(", ") + ". Replace each with a real file or folder, and the next backup will include it.") : null;
  const schedCard = h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const chosen = days.map((l) => l.firstChild).filter((c) => c.checked).map((c) => Number(c.dataset.day));
    try {
      await api("PUT", `/api/instances/${s.name}/backup-schedule`, { enabled: on.checked, time: time.value, days: chosen, keep: Number(keep.value), keep_weekly: Number(weekly.value), warn_minutes: Number(warn.value) });
      toast("Backup schedule saved."); refresh();
    } catch (x) { toast(x.message, true); }
  } },
    h("h2", {}, "Automatic backups"),
    h("p", { class: "muted small" }, "A running server can only be copied safely while it is stopped. So at backup time: the server tells players it is restarting, saves the world, stops, is copied and checked, and starts again. " + downNote),
    h("div", { class: "row" }, h("label", { for: "bk-on", style: "margin:0" }, on, " Back up automatically"), h("div", {}, time, h("span", { class: "muted small" }, " server time" + (zoneWord() ? ` (${zoneWord()})` : "")))),
    h("div", { class: "row wrap" }, days),
    h("div", { class: "row" },
      h("div", { class: "field grow" }, h("label", {}, "Keep the newest backups"), keep),
      h("div", { class: "field grow" }, h("label", {}, "Plus one a week for (weeks)"), weekly),
      h("div", { class: "field grow" }, h("label", {}, "Warn players (minutes)"), warn)),
    est,
    h("p", { class: "muted small" }, "A griefed world is sometimes noticed days later. The weekly copies let you go back further without keeping every day. Set the weekly number to 0 if disk space is tight."),
    sched.next ? h("p", { class: "small" }, `Next backup: ${fmtTime(sched.next)}`) : h("p", { class: "small muted" }, "Automatic backups are off."),
    lastLine, skippedNote,
    h("p", { class: "muted small" }, `If the computer is off or busy for more than ${sched.grace_hours} hours at backup time, that backup is skipped instead of stopping the server in the middle of the day.`),
    h("div", { class: "row end" }, h("button", { class: "btn primary", type: "submit" }, "Save schedule")));

  /* manual + list */
  const lt = st.last_test;
  const testLine = lt
    ? h("p", { class: "small " + (lt.ok === false ? "err" : "muted") }, `Last backup test (${fmtTime(lt.time)}, ${lt.file}): ${lt.message}`)
    : h("p", { class: "muted small" }, "A backup you have never tested is a guess. The newest backup is tested automatically once a week, and you can press Test on any of them. Testing unpacks it into a scratch folder and checks it, without touching your server.");
  const running = ["active", "activating", "deactivating"].includes(s.state);
  const restore = async (b) => {
    const warnTxt = `Restore ${s.name} from ${b.name}?\n\nThis replaces the server's world, mods and settings with that backup.` +
      (running ? "\nThe server will be stopped and started again." : "") +
      "\nYour current state is saved first as its own backup, so you can undo this.";
    if (!confirm(warnTxt)) return;
    startJob(api("POST", `/api/instances/${s.name}/backups/${encodeURIComponent(b.name)}/restore`, { confirm: true }), refresh);
  };
  const listCard = h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, "Backups"),
      h("button", { class: "btn primary", title: "Warns players, stops the server, copies it, starts it again", onclick: () => {
        if (running && !confirm("Back up now? The server will warn players, stop, be copied, and start again. It will be down for a few minutes.")) return;
        startJob(api("POST", `/api/instances/${s.name}/backups`, { mode: "clean" }), refresh);
      } }, "Back up now (safe)")),
    running ? h("div", { class: "row end" }, h("button", { class: "btn small", onclick: () => {
      if (!confirm("A copy taken while the server runs can be damaged (the world is changing as it is copied), so it might not restore. Use the safe backup if you can. Make a quick copy anyway?")) return;
      startJob(api("POST", `/api/instances/${s.name}/backups`, { mode: "live" }), refresh);
    } }, "Quick copy without stopping (can be damaged)")) : null,
    h("p", { class: "muted small" }, "Each backup is read back and checked when it is made. Worlds, mods, configs and settings are included. Libraries and logs are not (they download again)."),
    testLine,
    list.length ? h("div", { class: "list" }, list.map((b) => h("div", { class: "item" },
      h("div", { class: "grow" }, h("div", {}, b.name), h("div", { class: "muted small" }, `${fmtTime(b.time)} · ${fmtBytes(b.size)} · ${KIND_LABEL[b.kind] || b.kind}`)),
      h("a", { class: "btn small", href: `/api/instances/${encodeURIComponent(s.name)}/backups/${encodeURIComponent(b.name)}`, download: b.name }, "Download"),
      b.kind === "prerestore" ? null : h("button", { class: "btn small", title: "Unpacks it into a scratch folder and checks it. Your server is not touched.", onclick: () => startJob(api("POST", `/api/instances/${s.name}/backups/${encodeURIComponent(b.name)}/test`, {}), refresh) }, "Test"),
      h("button", { class: "btn small", onclick: () => restore(b) }, "Restore"),
      h("button", { class: "btn small danger", onclick: async () => { if (!confirm(`Delete ${b.name}? This cannot be undone.`)) return; try { await api("DELETE", `/api/instances/${s.name}/backups/${encodeURIComponent(b.name)}`); refresh(); } catch (e) { toast(e.message, true); } } }, "Delete"))))
      : h("p", { class: "muted" }, "No backups yet."));
  const ago = (t) => { if (!t) return "never"; const m = Math.round((Date.now() / 1000 - t) / 60); return m < 90 ? `${Math.max(m, 1)} minute(s) ago` : m < 2880 ? `${Math.round(m / 60)} hour(s) ago` : `${Math.round(m / 1440)} days ago`; };
  const offCard = h("div", { class: "card" }, h("h2", {}, "Separate copy"),
    off.configured
      ? h("div", {},
        h("p", { class: "small" }, "Copying new backups to ", h("code", {}, off.dest || "?"), ". Last success: " + ago(off.last_ok) + (off.copied_files != null ? `. ${off.copied_files} backup(s) there${off.missing ? `, ${off.missing} still to copy` : ""}.` : ".")),
        off.error ? h("p", { class: "err" }, off.error) : null,
        off.same_disk ? h("p", { class: "note warn" }, "This is on the same disk as the servers, so it does not protect against the disk dying.") : null,
        h("p", { class: "muted small" }, "It never deletes anything there. Stop or change it with sudo MCSoffbox off / set, on the server computer."))
      : h("div", {},
        h("p", {}, "Your backups are only on this computer. If its disk dies or someone deletes them, they are gone too."),
        h("div", { class: "row end" }, h("button", { class: "btn primary", onclick: () => showHowto("A separate copy of your backups", off.howto || []) }, "How to set it up"))));
  body.append(schedCard, listCard, offCard);
}

/* ---------- modals ---------- */
function modal(content) {
  const bg = h("div", { class: "modal-bg", onclick: (e) => { if (e.target === bg) bg.remove(); } }, h("div", { class: "modal", role: "dialog", "aria-modal": "true" }, content));
  document.body.append(bg);
  const first = bg.querySelector("input,button,select"); if (first) first.focus();
  document.addEventListener("keydown", function esc(e) { if (e.key === "Escape") { bg.remove(); document.removeEventListener("keydown", esc); } });
  return bg;
}

async function openCreate() {
  let eula = { agreed: true, port: 25565 };
  try { eula = await api("GET", "/api/newserver"); } catch (e) { if (e.message === "login required") return; /* else use the defaults */ }
  const name = h("input", { type: "text", id: "nn", maxlength: "64", placeholder: "survival", autocomplete: "off", required: true });
  const op = h("input", { type: "text", id: "op", maxlength: "16", placeholder: "YourMinecraftName", autocomplete: "off", required: true });
  const seed = h("input", { type: "text", id: "sd", maxlength: "128", placeholder: "blank = random", autocomplete: "off" });
  const port = h("input", { type: "number", id: "pt", min: "1024", max: "65535", value: String(eula.port || 25565), required: true });
  const agree = h("input", { type: "checkbox", id: "ag" });
  const err = h("div", { class: "err", role: "alert" });
  /* A game server, or a Velocity proxy: a proxy has no world, whitelist or EULA, so those fields go away. */
  const game = h("input", { type: "radio", name: "kind", id: "k-game", value: "game", checked: true });
  const proxy = h("input", { type: "radio", name: "kind", id: "k-proxy", value: "proxy" });
  const gameOnly = h("div", {},
    h("p", { class: "muted small" }, "Create makes the server's folder and settings, not the world. The world is made the first time the server starts, so you can choose its software, mods and world settings before that."),
    h("div", { class: "field" }, h("label", { for: "op" }, "Your Minecraft name"), op, h("div", { class: "muted small" }, "You become the operator and are the first name on the whitelist. Only whitelisted players can join; add friends later in the Players panel.")),
    h("div", { class: "field" }, h("label", { for: "sd" }, "World seed (optional)"), seed, h("div", { class: "muted small" }, "Makes the same world every time. Leave blank for a random one. It can be changed until the server's first start, not after.")),
    eula.agreed ? h("p", { class: "muted small" }, "You have already accepted the Minecraft EULA on this machine.")
      : h("div", { class: "field" }, h("label", {}, agree, " I accept the ", h("a", { href: eula.url, target: "_blank", rel: "noopener noreferrer" }, "Minecraft EULA ↗")), h("div", { class: "muted small" }, "Required by Mojang to run a server. Nothing is set without your yes.")));
  const proxyNote = h("div", { class: "note warn hidden" }, "Velocity sits in front of your game servers: players connect to it, and it passes them on. ",
    "Its settings (velocity.toml) are set by hand for now. Until the game servers behind it are set up for it, don't open its port to the internet.",
    eula.door ? h("p", {}, h("strong", {}, "Port: "), eula.door.charAt(0).toUpperCase() + eula.door.slice(1)) : null);
  /* The proxy is the door, so it starts on Minecraft's own port. Switching back gives the next free port again. */
  const pick = () => {
    const p = proxy.checked; gameOnly.classList.toggle("hidden", p); proxyNote.classList.toggle("hidden", !p); op.required = !p;
    port.value = String(p ? (eula.proxy_port || 25565) : (eula.port || 25565));
  };
  game.addEventListener("change", pick); proxy.addEventListener("change", pick);
  const bg = modal(h("form", { onsubmit: async (e) => {
    e.preventDefault(); err.textContent = "";
    try {
      const r = await api("POST", "/api/instances", { name: name.value.trim(), kind: proxy.checked ? "proxy" : "game", agree: agree.checked, op_name: op.value.trim(), port: Number(port.value), seed: seed.value.trim() });
      bg.remove(); await refreshServers(); location.hash = `#/s/${name.value.trim()}/mods`;
      if (r.warning) toast("Proxy created. Note: " + r.warning, true);
      else toast(proxy.checked ? "Proxy created. Download Velocity next." : "Server created. Pick its software next.");
    } catch (x) { err.textContent = x.message; }
  } }, h("h2", {}, "New server"),
    h("fieldset", { class: "field" }, h("legend", {}, "Kind"),
      h("label", { for: "k-game", class: "chip" }, game, " Minecraft server"), " ",
      h("label", { for: "k-proxy", class: "chip" }, proxy, " Velocity proxy")),
    proxyNote,
    h("div", { class: "field" }, h("label", { for: "nn" }, "Name"), name, h("div", { class: "muted small" }, "Letters, numbers, dot, underscore, dash.")),
    h("div", { class: "field" }, h("label", { for: "pt" }, "Port"), port, h("div", { class: "muted small" }, "The port players connect to. Each server needs its own. A port other than 25565 cuts down random scanner traffic, but it is not security.")),
    gameOnly,
    err, h("div", { class: "row end" }, h("button", { class: "btn", type: "button", onclick: () => bg.remove() }, "Cancel"), h("button", { class: "btn primary", type: "submit" }, "Create"))));
}

async function openSettings() {
  try { state.settings = await api("GET", "/api/settings"); } catch (e) { if (e.message === "login required") return; /* else show what is known */ }
  const season = h("input", { type: "checkbox", checked: !seasonOff, onchange: () => setSeasonOff(!season.checked) });
  /* #52: saved on the server for everyone, not in this browser. Turning it off stops the request to GitHub altogether. */
  const releases = h("input", { type: "checkbox", checked: state.settings.release_check !== false, onchange: async () => {
    releases.disabled = true;
    try { state.settings = await api("PUT", "/api/settings", { release_check: releases.checked }); refreshNotices(); }
    catch (e) { releases.checked = !releases.checked; toast(e.message, true); }
    releases.disabled = false;
  } });
  /* #26: also saved on the server for everyone. One switch per setting, each saved as soon as it is changed. */
  const serverSwitch = (key) => { const box = h("input", { type: "checkbox", checked: !!state.settings[key], onchange: async () => {
    box.disabled = true;
    try { state.settings = await api("PUT", "/api/settings", { [key]: box.checked }); refreshNotices(); }
    catch (e) { box.checked = !box.checked; toast(e.message, true); }
    box.disabled = false;
  } }); return box; };
  const eulaCheck = serverSwitch("eula_check"), eulaSay = serverSwitch("eula_say"), skins = serverSwitch("player_skins");
  const bg = modal(h("div", {}, h("h2", {}, "Settings"),
  h("p", { class: "muted small" }, `This interface is listening on ${state.settings.listen}:${state.settings.port}.\n These settings are for the server unless noted.`),
    h("div", { class: "field" }, h("label", { class: "chip" }, season, " Seasonal colours"),
      h("div", { class: "muted small" }, "Shown from 1 December to 1 January. Remembered in this browser only.")),
    h("div", { class: "field" }, h("label", { class: "chip" }, releases, " Tell me when a new Magrathea is out"),
      h("div", { class: "muted small" }, `You have Magrathea ${state.settings.version || "unknown"}. This checks GitHub (api.github.com) once a day for the list of releases. Nothing is downloaded or installed.`)),
    h("div", { class: "field" }, h("label", { class: "chip" }, eulaCheck, " Tell me when Mojang changes the Minecraft EULA"),
      h("div", { class: "muted small" }, "Checks the EULA (minecraft.net) once a day. If the text has changed, your servers keep running as they are; you are asked to accept the new text when you next make a server.")),
    h("div", { class: "field" }, h("label", { class: "chip" }, eulaSay, " Also tell players in game when the EULA changes"),
      h("div", { class: "muted small" }, "Sends one message to everyone on each running server, not just operators. Off by default.")),
    h("div", { class: "field" }, h("label", { class: "chip" }, skins, " Show players' skins"),
      h("div", { class: "muted small" }, "In the players panel, so you can see who a name belongs to before you add them. Skins are fetched from Mojang (sessionserver.mojang.com, textures.minecraft.net) and cached for an hour. Off: only names and UUIDs are shown.")),
    h("p", { class: "small" }, state.settings.curseforge_available ? "Mod search: Modrinth and CurseForge." : "Mod search: Modrinth. CurseForge is not available: the operator can add a key on the server with sudo MCScred set curseforge."),
    Object.keys(dismissed()).length ? h("div", { class: "row" }, h("span", { class: "muted small grow" }, "Notices you have hidden stay hidden in this browser."),
      h("button", { class: "btn small", onclick: (e) => { try { localStorage.removeItem("mcs-dismissed"); } catch { /* nothing stored */ } e.target.disabled = true; e.target.textContent = "Shown again"; refreshNotices(); } }, "Show hidden notices again")) : null,
    h("div", { class: "row end" }, h("button", { class: "btn", onclick: () => { bg.remove(); openHelp(); } }, "Help"),
      h("button", { class: "btn", onclick: () => bg.remove() }, "Close"))));
}

/* ---------- help (#35) ----------
   What the page does, everyday console commands, and the MCS commands. The last part is help.txt as MCShelp prints it,
   read from the server, so the page and MCShelp always say the same thing. Text in `backticks` is shown as code. */
const HELP_PAGE = [
  "Start, stop and restart a server, and watch and type in its console.",
  "Change the game and server settings, and look players up (with their skin) before adding them to the whitelist (Players).",
  "Pick the server software, and find, add, update and remove mods (Mods & jar).",
  "Upload jars and config files, and delete them (Files).",
  "Make, restore and test backups, and set when they run (Backups).",
  "Make a new server.",
];
const HELP_MACHINE = [
  "Web keys for this page: `sudo MCSkey`.",
  "Start a server when the machine boots: `sudo systemctl enable MCS@<server>`.",
  "Remote control (RCON or the management server): `sudo MCSrcon`.",
  "A separate copy of the backups that this page and mods can't delete: `sudo MCSoffbox`.",
  "The CurseForge key: `sudo MCScred`.",
  "Delete a server: `MCSdelete <server>`. Put it back: the Deleted servers card on the home page, or `MCSdelete restore <folder>`.",
];
const HELP_CONSOLE = [
  "`help`: the commands this server has. Mods add their own.",
  "`list`: who is online.",
  "`say <message>`: a message to everyone.",
  "`whitelist add <name>`, `whitelist remove <name>`: who can join. The whitelist is on.",
  "`op <name>`, `deop <name>`: who can use commands in the game.",
  "`time set day`, `weather clear`.",
  "`gamerule <rule> <value>`: the rule names depend on the Minecraft version.",
  "`save-all`: save the world now.",
];
async function openHelp() {
  const mcs = h("pre", { class: "console helptext" }, "Loading…");
  const list = (lines) => h("ul", {}, ...lines.map((l) => h("li", {}, rich(l))));
  const bg = modal(h("div", {}, h("h2", {}, "Help"),
    h("p", {}, "Step-by-step guides are on the ", outLink("https://github.com/snkiz/Magrathea/wiki", "Magrathea wiki"), "."),
    h("h3", { class: "group" }, "What this page can do"), list(HELP_PAGE),
    h("h3", { class: "group" }, "What needs someone at the machine"),
    h("p", { class: "muted small" }, "These are typed on the server itself, or over SSH. The ones with sudo need the operator."), list(HELP_MACHINE),
    h("p", { class: "small" }, "Anything this page doesn't do, you can do from a desktop with a file browser and a text editor. ",
      rich("`MCSbrowse` opens a server's folder.")),
    h("h3", { class: "group" }, "Console basics"),
    h("p", { class: "muted small" }, "Typed in the Console tab, without the / you use in the game."), list(HELP_CONSOLE),
    h("p", { class: "small" }, "Use the Stop button rather than typing ", h("code", {}, "stop"), ": the button warns the players and gives them time first."),
    h("details", {}, h("summary", {}, h("h3", { class: "inline" }, "The MCS commands"), h("span", { class: "muted small" }, " what MCShelp prints")), mcs),
    h("div", { class: "row end" }, h("button", { class: "btn primary", onclick: () => bg.remove() }, "Close"))));
  bg.firstChild.classList.add("wide");
  try { const r = await api("GET", "/api/help"); mcs.textContent = r.text || "The help file could not be read. Run MCShelp on the server."; }
  catch (e) { mcs.textContent = e.message; }
}

boot();
