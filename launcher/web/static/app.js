// AZ AI Center web launcher (no framework, no build step, no external requests).
"use strict";

const SECTIONS = ["home", "chat", "images", "agents", "runner", "skills", "models", "services", "accounts", "settings"]
  .map((id) => ({ id }));
// Inline stroke icons (24×24) so nothing depends on emoji fonts or external files.
const ICONS = {
  home: "M3 11l9-8 9 8M5 9.5V20h5v-6h4v6h5V9.5",
  chat: "M4 5h16v11H9l-5 4z",
  images: "M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 6M15.5 8.5h.01",
  agents: "M5 9h14v10H5zM12 5v4M9 13h.01M15 13h.01M9 16h6",
  runner: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  skills: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  models: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
  services: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
  accounts: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1-4 4-6 8-6s7 2 8 6",
  settings: "M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1M15 4v4M9 10v4M17 16v4",
  pause: "M8 5v14M16 5v14",
  power: "M12 3v8M6.3 6.3a8 8 0 1 0 11.4 0",
  play: "M7 5l12 7-12 7z",
  popout: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
};

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "svg-icon");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

const POLL_MS = 5000;
const params = new URLSearchParams(location.search);
const solo = params.get("solo") === "1";
const state = { ui: null, dict: {}, status: null, section: "home", statusError: false };

const $ = (id) => document.getElementById(id);

function t(key, vars = {}) {
  const text = state.dict[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => (name in vars ? String(vars[name]) : `{${name}}`));
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (name === "class") node.className = value;
    else if (name === "text") node.textContent = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  for (const child of children.flat()) if (child != null) node.append(child);
  return node;
}

async function api(path, options = {}) {
  const init = { credentials: "same-origin", headers: {}, ...options };
  if (init.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  if (init.method && init.method !== "GET") init.headers["X-AZ-UI"] = "1";
  const reply = await fetch(path, init);
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.error || data.output || `HTTP ${reply.status}`);
  return data;
}

function toast(message) {
  const box = $("toast");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, 4500);
}

function timeText(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(state.ui.lang, sameDay ? { hour: "2-digit", minute: "2-digit" }
    : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function elapsedText(seconds) {
  if (!seconds) return "";
  const total = Math.max(0, Math.floor(Date.now() / 1000 - seconds));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

// ----- settings: theme, scale, language -----
function applyTheme() {
  const theme = state.ui.theme === "system"
    ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : state.ui.theme;
  document.documentElement.dataset.theme = theme;
  document.documentElement.style.setProperty("--scale", state.ui.scale);
}

async function loadLanguage() {
  const reply = await fetch(`/i18n/${state.ui.lang}.json`, { credentials: "same-origin" });
  state.dict = await reply.json();
  document.documentElement.lang = state.ui.lang;
  document.querySelectorAll("[data-i18n]").forEach((node) => { node.textContent = t(node.dataset.i18n); });
  $("sidebar").setAttribute("aria-label", t("nav.home"));
}

let pendingUi = Promise.resolve();

function saveUi(patch) {
  pendingUi = pendingUi.then(() => persistUi(patch));
  return pendingUi;
}

async function persistUi(patch) {
  try {
    state.ui = await api("/api/ui", { method: "PUT", body: patch });
    applyTheme();
    if ("lang" in patch) await loadLanguage();
    renderAll();
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
    renderAll();
  }
}

// ----- navigation -----
function visibleSections() {
  return SECTIONS.filter((section) => state.ui.sections?.[section.id] !== false);
}

function renderNav() {
  const list = $("nav-list");
  list.replaceChildren(...visibleSections().map((section) => el("li",
    { class: `nav-item${section.id === state.section ? " active" : ""}`, "data-section": section.id },
    el("button", {
      type: "button", class: "nav-link", title: t(`nav.${section.id}`),
      "aria-current": section.id === state.section ? "page" : null,
      onclick: () => { location.hash = section.id; },
    }, el("span", { class: "nav-icon" }, icon(section.id)),
       el("span", { class: "nav-label", text: t(`nav.${section.id}`) })),
    state.ui.features.popouts ? el("button", {
      type: "button", class: "nav-pop", title: t("nav.popout"), "aria-label": `${t("nav.popout")}: ${t(`nav.${section.id}`)}`,
      onclick: () => popout(section.id),
    }, icon("popout")) : null)));
}

function popout(id) {
  const bridge = window.pywebview && window.pywebview.api;
  if (bridge && bridge.open_window) return bridge.open_window(id, t(`nav.${id}`));
  window.open(`/?view=${encodeURIComponent(id)}&solo=1`, `az-${id}`, "width=1100,height=760");
}

function currentFromLocation() {
  const wanted = location.hash.slice(1) || params.get("view") || "home";
  return visibleSections().some((section) => section.id === wanted) ? wanted : "home";
}

// ----- status bar -----
function chip(cls, text, title) {
  return el("li", { class: `chip ${cls}`, title: title || text }, el("span", { class: "chip-text", text }));
}

function agentChip(agent) {
  const cls = { running: "run", ok: "ok", quota: "warn", auth: "bad", network: "bad", execution: "warn" }[agent.state] || "";
  let text = `${agent.name}: ${t(`agent.${agent.state}`)}`;
  const details = [];
  if (agent.retry_at) details.push(t("agent.until", { time: timeText(agent.retry_at) }));
  if (agent.reset_at) details.push(t("agent.reset", { time: timeText(agent.reset_at) }));
  if (details.length) text += ` · ${details.join(" · ")}`;
  return chip(cls, text);
}

function runnerChip(runner) {
  const cls = { running: "run", idle: "ok", waiting: "warn", paused: "warn", pausing: "warn", error: "bad", failed: "bad" }[runner.status] || "";
  const parts = [`${runner.name}: ${t(`runner.${runner.status}`)}`];
  if (runner.task) parts.push(runner.task);
  if (runner.agent) parts.push(`${runner.agent}${runner.attempt ? ` #${runner.attempt}` : ""}`);
  if (runner.started_at) parts.push(elapsedText(runner.started_at));
  const holds = Object.entries(runner.holds || {}).map(([name, why]) => `${name}: ${why}`);
  const title = [parts.join(" · "), t("runner.queue", runner.counts), runner.project, ...holds].filter(Boolean).join("\n");
  return chip(cls, parts.join(" · "), title);
}

function renderSessionControls() {
  const phase = state.session;
  const enabled = state.ui.features.sessionControls;
  $("btn-pause").hidden = !state.ui.features.runnerPause;
  $("btn-stop-all").hidden = !enabled;
  $("btn-resume-all").hidden = !enabled;
  $("btn-stop-all").disabled = state.sessionBusy || ![null, "stopping"].includes(phase);
  $("btn-resume-all").disabled = state.sessionBusy || !["stopped", "resuming"].includes(phase);
  $("session-state").textContent = state.sessionBusy ? t("session.working") :
    (enabled && phase ? t(`session.${phase}`) : "");
}

function renderStatus() {
  renderSessionControls();
  const data = state.status;
  if (!data || data.error) {
    const text = state.statusError || data?.error ? t("status.error") : t("status.loading");
    $("services-chips").replaceChildren(chip("muted", text, data?.error));
    for (const id of ["agents-chips", "runners-chips", "profile-chips"]) $(id).replaceChildren();
    $("btn-pause").disabled = true;
    return;
  }
  $("services-chips").replaceChildren(...data.services.map((service) =>
    chip(service.state === "ready" ? "ok" : service.up ? "warn" : "", service.name,
      `${service.name} :${service.port} — ${t(serviceLabel(service))}`)));
  $("agents-chips").replaceChildren(...data.agents.map(agentChip),
    chip(data.aider_open ? "ok" : "", `Aider: ${t(data.aider_open ? "parity.open" : "parity.idle")}`));
  $("runners-chips").replaceChildren(...(data.runners.length ? data.runners.map(runnerChip) : [chip("muted", t("status.noRunners"))]));
  const profile = data.profile || {};
  $("profile-chips").replaceChildren(profile.enabled && profile.active
    ? chip("ok", profile.active) : chip("muted", t("status.profileOff")));
  const allPaused = data.runners.length > 0 && data.runners.every((runner) => runner.paused);
  const pause = $("btn-pause");
  if (pause.dataset.mode !== (allPaused ? "resume" : "pause")) {
    pause.dataset.mode = allPaused ? "resume" : "pause";
    pause.querySelector(".ico").replaceChildren(icon(allPaused ? "play" : "pause"));
  }
  $("btn-pause-text").textContent = t(allPaused ? "actions.resume" : "actions.pause");
  pause.disabled = data.runners.length === 0 || state.sessionBusy || !!state.session;
  $("topbar").title = t("status.updated", { time: timeText(data.time) });
}

async function refreshStatus() {
  try {
    const [status, session] = await Promise.all([api("/api/status"), api("/api/session")]);
    state.status = status;
    state.session = session.phase;
    state.statusError = false;
  } catch (error) {
    state.statusError = true;
    state.status = { error: error.message };
  }
  renderStatus();
  if ($("home-overview")) $("home-overview").replaceChildren(...overviewCards());
  updateParityStatus();
  updateMediaStatus();
}

async function changeSession(action) {
  if (state.sessionBusy) return;
  if (action === "stop-all" && !window.confirm(t("session.confirm"))) return;
  state.sessionBusy = true;
  renderStatus();
  try {
    await api(`/api/${action}`, { method: "POST", body: {} });
    toast(t(action === "stop-all" ? "session.saved" : "session.restored"));
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
  } finally {
    state.sessionBusy = false;
    await refreshStatus();
  }
}

async function togglePause() {
  const mode = $("btn-pause").dataset.mode === "resume" ? "resume" : "pause";
  $("btn-pause").disabled = true;
  try {
    await api(`/api/runner/${mode}`, { method: "POST", body: {} });
    toast(t(mode === "pause" ? "actions.paused" : "actions.resumed"));
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
  }
  await refreshStatus();
}

// ----- sections -----
function overviewCards() {
  const data = state.status;
  if (!data || data.error) return [el("p", { class: "muted", text: t(data?.error ? "status.error" : "status.loading") })];
  const up = data.services.filter((service) => service.state === "ready").length;
  return [
    el("section", { class: "card", "data-card": "services" },
      el("h2", { text: t("home.services", { up, total: data.services.length }) }),
      el("ul", {}, data.services.map((service) => el("li", {},
        el("span", { text: service.name }), el("span", { text: `:${service.port} · ${t(serviceLabel(service))}` }))))),
    el("section", { class: "card", "data-card": "agents" },
      el("h2", { text: t("home.agents") }),
      el("ul", {}, data.agents.map((agent) => el("li", {},
        el("span", { text: agent.name }),
        el("span", { text: [t(`agent.${agent.state}`), agent.retry_at && t("agent.until", { time: timeText(agent.retry_at) })].filter(Boolean).join(" · ") }))))),
    el("section", { class: "card", "data-card": "runners" },
      el("h2", { text: t("home.runners") }),
      el("ul", {}, data.runners.map((runner) => el("li", { class: "stack" },
        el("span", { text: `${runner.name}: ${t(`runner.${runner.status}`)}${runner.task ? ` · ${runner.task}` : ""}` }),
        el("span", { text: t("runner.queue", runner.counts) })))))];
}

function homeView() {
  return [el("p", { class: "lead", text: t("home.intro") }),
    el("div", { class: "cards", id: "home-overview" }, overviewCards()), homeActions()];
}

function stubView(id) {
  return [el("section", { class: "card stub", "data-stub": id },
    el("h2", { text: t("stub.title") }), el("p", { class: "muted", text: t(`stub.${id}`) }))];
}

function renderSection() {
  const id = state.section;
  $("section-title").textContent = t(`nav.${id}`);
  document.title = `${t(`nav.${id}`)} — AZ AI Center`;
  const views = { home: homeView, settings: settingsView, ...parityViews,
    chat: () => mediaView("chat"), images: () => mediaView("images") };
  const view = views[id] ? views[id]() : stubView(id);
  if (solo) view.push(el("p", {}, el("a", { href: `/#${id}`, target: "_blank", text: t("solo.back") })));
  $("section-body").replaceChildren(...view);
  document.body.dataset.section = id;
  updateParityStatus();
  updateMediaStatus();
}

function renderAll() {
  renderNav();
  renderStatus();
  renderSection();
}

function onRoute() {
  state.section = currentFromLocation();
  renderAll();
  if (state.section === "settings") loadSettingsLibrary();
}

async function start() {
  if (solo) document.body.classList.add("solo");
  document.querySelectorAll("[data-icon]").forEach((node) => node.replaceChildren(icon(node.dataset.icon)));
  [state.ui, state.parity] = await Promise.all([api("/api/ui"), api("/api/parity")]);
  applyTheme();
  await loadLanguage();
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", applyTheme);
  $("btn-pause").addEventListener("click", togglePause);
  $("btn-stop-all").addEventListener("click", () => changeSession("stop-all"));
  $("btn-resume-all").addEventListener("click", () => changeSession("resume-all"));
  window.addEventListener("hashchange", onRoute);
  onRoute();
  await refreshStatus();
  setInterval(refreshStatus, POLL_MS);
}

start().catch((error) => {
  document.body.textContent = `AZ AI Center: ${error.message}`;
});
