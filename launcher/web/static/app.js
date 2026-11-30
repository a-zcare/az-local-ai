// AZ AI Center web launcher (no framework, no build step, no external requests).
"use strict";

const SECTIONS = ["home", "chat", "images", "agents", "runner", "schedule", "decisions", "skills", "models", "services", "accounts", "setup", "doctor", "backups", "profiles", "updates", "settings"]
  .map((id) => ({ id }));
// Inline stroke icons (24×24) so nothing depends on emoji fonts or external files.
const ICONS = {
  home: "M3 11l9-8 9 8M5 9.5V20h5v-6h4v6h5V9.5",
  chat: "M4 5h16v11H9l-5 4z",
  images: "M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 6M15.5 8.5h.01",
  agents: "M5 9h14v10H5zM12 5v4M9 13h.01M15 13h.01M9 16h6",
  runner: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  schedule: "M4 6h16v14H4zM4 10h16M8 4v4M16 4v4M12 13v4h3",
  decisions: "M4 4h16v13H9l-5 4zM8 8h8M8 12h5",
  skills: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  models: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
  services: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01",
  accounts: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1-4 4-6 8-6s7 2 8 6",
  updates: "M20 7v5h-5M4 17v-5h5M5 9a8 8 0 0 1 13-3l2 3M4 15l2 3a8 8 0 0 0 13-3",
  setup: "M5 4h14v16H5zM8 9l2 2 4-4M8 15h8",
  doctor: "M3 12h4l2-5 4 10 2-5h6",
  backups: "M4 4h16v5H4zM5 9v11h14V9M9 13h6",
  profiles: "M4 7h16M4 17h16M8 4v6M16 14v6",
  settings: "M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1M15 4v4M9 10v4M17 16v4",
  pause: "M8 5v14M16 5v14",
  power: "M12 3v8M6.3 6.3a8 8 0 1 0 11.4 0",
  play: "M7 5l12 7-12 7z",
  sidebar: "M4 5h16v14H4zM9 5v14M15 9l-3 3 3 3",
  arrow: "M5 12h14m-5-5 5 5-5 5",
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
const state = { ui: null, dict: {}, status: null, section: "home", statusError: false, events: [], previousStatus: null };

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
  $("sidebar").setAttribute("aria-label", t("layout.navigation"));
  updateNavigationToggle();
}

let pendingUi = Promise.resolve();

function saveUi(patch) {
  pendingUi = pendingUi.then(() => persistUi(patch));
  return pendingUi;
}

async function persistUi(patch) {
  const focusedId = document.activeElement?.id;
  try {
    state.ui = await api("/api/ui", { method: "PUT", body: patch });
    applyTheme();
    if ("lang" in patch) await loadLanguage();
    renderAll();
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
    renderAll();
  } finally {
    if (focusedId) $(focusedId)?.focus({ preventScroll: true });
  }
}

// ----- navigation -----
function visibleSections() {
  const profile = activeProfile();
  return SECTIONS.filter(({ id }) => state.ui.sections?.[id] !== false && (!profile || profile.sections.includes(id)));
}

function updateNavigationToggle() {
  const expanded = document.body.dataset.nav !== "collapsed";
  const toggle = $("nav-toggle");
  const label = t(expanded ? "layout.collapse" : "layout.expand");
  toggle.setAttribute("aria-expanded", String(expanded));
  toggle.setAttribute("aria-label", label);
  toggle.title = label;
}

function renderNav() {
  const focused = document.activeElement.closest(".nav-item");
  const wasPopout = document.activeElement.matches(".nav-pop");
  const sectionId = focused?.dataset.section;
  const list = $("nav-list");
  list.replaceChildren(...visibleSections().map((section) => el("li",
    { class: `nav-item${section.id === state.section ? " active" : ""}`, "data-section": section.id },
    el("button", {
      type: "button", class: "nav-link", title: t(`nav.${section.id}`), "aria-label": t(`nav.${section.id}`),
      "aria-current": section.id === state.section ? "page" : null,
      onclick: () => { location.hash = section.id; },
    }, el("span", { class: "nav-icon" }, icon(section.id)),
       el("span", { class: "nav-label", text: t(`nav.${section.id}`) })),
    state.ui.features.popouts ? el("button", {
      type: "button", class: "nav-pop", title: t("nav.popout"), "aria-label": `${t("nav.popout")}: ${t(`nav.${section.id}`)}`,
      onclick: () => popout(section.id),
    }, icon("popout")) : null)));
  if (sectionId) list.querySelector(`[data-section="${sectionId}"] .nav-${wasPopout ? "pop" : "link"}`)?.focus({ preventScroll: true });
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

function renderChips(id, chips) {
  const list = $(id);
  chips.forEach((chip, index) => {
    const details = chip.title;
    chip.removeAttribute("title");
    if (!chip.classList.contains("muted")) {
      chip.tabIndex = 0;
      chip.dataset.tooltip = details;
      chip.setAttribute("aria-label", details);
    }
    const current = list.children[index];
    if (!current) list.append(chip);
    else if (current.classList.contains("muted") !== chip.classList.contains("muted")) current.replaceWith(chip);
    else {
      current.className = chip.className;
      if (current.firstChild.textContent !== chip.firstChild.textContent) current.firstChild.textContent = chip.firstChild.textContent;
      if (current.tabIndex === 0 && current.dataset.tooltip !== details) {
        current.dataset.tooltip = details;
        current.setAttribute("aria-label", details);
        if (current === tooltipTarget) showTooltip(current);
      }
    }
  });
  while (list.children.length > chips.length) list.lastChild.remove();
  if (tooltipTarget && !tooltipTarget.isConnected) hideTooltip();
}

let tooltipTarget = null;
let tooltipTimer;

function showTooltip(target) {
  clearTimeout(tooltipTimer);
  tooltipTarget = target;
  const tooltip = $("status-tooltip");
  tooltip.textContent = target.dataset.tooltip;
  tooltip.hidden = false;
  const { left, top, bottom } = target.getBoundingClientRect();
  const gap = 8;
  tooltip.style.left = `${Math.max(gap, Math.min(left, innerWidth - tooltip.offsetWidth - gap))}px`;
  tooltip.style.top = `${bottom + tooltip.offsetHeight + gap <= innerHeight ? bottom + gap : Math.max(gap, top - tooltip.offsetHeight - gap)}px`;
}

function hideTooltip() {
  clearTimeout(tooltipTimer);
  tooltipTarget = null;
  $("status-tooltip").hidden = true;
}

function setupTooltips() {
  const topbar = $("topbar");
  for (const event of ["pointerover", "focusin"]) {
    topbar.addEventListener(event, ({ target }) => {
      const trigger = target.closest("[data-tooltip]");
      if (trigger) showTooltip(trigger);
    });
  }
  for (const event of ["pointerout", "focusout"]) {
    topbar.addEventListener(event, ({ target, relatedTarget }) => {
      if (!tooltipTarget?.contains(target) || tooltipTarget.contains(relatedTarget)) return;
      if (event === "focusout") hideTooltip();
      else if (document.activeElement !== tooltipTarget) {
        clearTimeout(tooltipTimer);
        tooltipTimer = setTimeout(hideTooltip, 200);
      }
    });
  }
  const tooltip = $("status-tooltip");
  tooltip.addEventListener("pointerenter", () => clearTimeout(tooltipTimer));
  tooltip.addEventListener("pointerleave", () => {
    if (document.activeElement !== tooltipTarget) hideTooltip();
  });
  topbar.addEventListener("scroll", hideTooltip);
  window.addEventListener("resize", hideTooltip);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") hideTooltip(); });
}

function agentChip(agent, compact = false) {
  const cls = { running: "run", ok: "ok", quota: "warn", auth: "bad", network: "bad", execution: "warn", "key-required": "warn", "model-required": "warn" }[agent.state] || "";
  let text = `${agent.name}: ${t(`agent.${agent.state}`)}`;
  const details = [];
  const account = compact && accountStatus(agent.id);
  if (account) details.push(accountText(account));
  if (agent.retry_at) details.push(t("agent.until", { time: timeText(agent.retry_at) }));
  if (agent.reset_at) details.push(t("agent.reset", { time: timeText(agent.reset_at) }));
  if (details.length) text += ` · ${details.join(" · ")}`;
  const authState = account && ["signed-out", "missing"].includes(account.state) && agent.state !== "running";
  return chip(authState ? "warn" : cls, compact ? agent.name : text, text);
}

function runnerChip(runner) {
  const cls = { running: "run", idle: "ok", waiting: "warn", paused: "warn", pausing: "warn", error: "bad", failed: "bad" }[runner.status] || "";
  const parts = [`${runner.name}: ${t(`runner.${runner.status}`)}`];
  if (runner.task) parts.push(runner.task);
  if (runner.agent) parts.push(`${runner.agent}${runner.attempt ? ` #${runner.attempt}` : ""}`);
  if (runner.started_at) parts.push(elapsedText(runner.started_at));
  const holds = Object.entries(runner.holds || {}).map(([name, why]) => `${name}: ${why}`);
  const title = [parts.join(" · "), t("runner.queue", runner.counts), runner.project, ...holds].filter(Boolean).join("\n");
  const label = runner.agent && runner.task ? `${runner.task} · ${runner.agent}` : parts[0];
  return chip(cls, label, title);
}

function renderSessionControls() {
  const phase = state.session;
  const enabled = state.ui.features.sessionControls;
  $("btn-pause").hidden = !state.ui.features.runnerPause;
  $("btn-stop-all").hidden = !enabled;
  $("btn-resume-all").hidden = !enabled;
  $("btn-stop-all").disabled = state.sessionBusy || ![null, "stopping"].includes(phase);
  $("btn-resume-all").disabled = state.sessionBusy || !["stopped", "resuming"].includes(phase);
  for (const id of ["btn-stop-all", "btn-resume-all"]) {
    $(id).setAttribute("aria-busy", String(state.sessionBusy === id));
  }
  $("session-state").textContent = state.sessionBusy ? t("session.working") :
    (enabled && phase ? t(`session.${phase}`) : "");
}

function renderStatus() {
  renderSessionControls();
  profilePicker();
  const data = state.status;
  if (!data || data.error) {
    const text = state.statusError || data?.error ? t("status.error") : t("status.loading");
    hideTooltip();
    renderChips("services-chips", [chip("muted", text)]);
    $("status-updated").textContent = "";
    for (const id of ["agents-chips", "runners-chips"]) $(id).replaceChildren();
    $("btn-pause").disabled = true;
    return;
  }
  const services = data.services.map((service) =>
    chip(service.state === "ready" ? "ok" : service.up ? "warn" : "", service.name,
      `${service.name} · ${t(serviceLabel(service))} · ${t("layout.port")} ${service.port}`
      + (service.id === "ollama" && accountStatus("ollama")?.state === "ready"
        ? ` · ${aw("modelCount", { count: accountStatus("ollama").models.length })}` : "")));
  const models = modelStatusChip(data.model_job);
  renderChips("services-chips", models ? [...services, models] : services);
  const standard = data.agents.filter(({ id }) => ["claude", "codex", "qwen"].includes(id));
  const additional = data.agents.filter(({ id, state }) => !["claude", "codex", "qwen"].includes(id)
    && ["running", "quota", "auth", "network", "key-required", "model-required"].includes(state));
  const extra = additional.length ? [chip(additional.some(({ state }) => state === "running") ? "run" : "warn",
    t("registry.statusCount", { count: additional.length }),
    additional.map((agent) => `${agent.name}: ${t(`agent.${agent.state}`)}${agent.retry_at ?
      ` · ${t("agent.until", { time: timeText(agent.retry_at) })}` : ""}`).join("\n"))] : [];
  renderChips("agents-chips", [...standard.map((agent) => agentChip(agent, true)), ...extra,
    chip(data.aider_open ? "ok" : "", "Aider", `Aider · ${t(data.aider_open ? "parity.open" : "parity.idle")}`),
    ...accountsChips()]);
  renderChips("runners-chips", data.runners.length ? data.runners.map(runnerChip) : [chip("muted", t("status.noRunners"))]);
  const allPaused = data.runners.length > 0 && data.runners.every((runner) => runner.paused);
  const pause = $("btn-pause");
  if (pause.dataset.mode !== (allPaused ? "resume" : "pause")) {
    pause.dataset.mode = allPaused ? "resume" : "pause";
    pause.querySelector(".ico").replaceChildren(icon(allPaused ? "play" : "pause"));
  }
  $("btn-pause-text").textContent = t(allPaused ? "actions.resume" : "actions.pause");
  pause.disabled = data.runners.length === 0 || state.sessionBusy || !!state.session;
  $("status-updated").textContent = t("status.updated", { time: timeText(data.time) });
}

async function refreshStatus() {
  try {
    const [status, session] = await Promise.all([api("/api/status"), api("/api/session")]);
    state.status = status;
    if (!status.error) {
      rememberEvents(status);
      await refreshProfiles(status.profile?.revision).catch(() => {});
    }
    state.session = session.phase;
    state.statusError = false;
  } catch (error) {
    state.statusError = true;
    state.status = { error: error.message };
  }
  renderStatus();
  if ($("home-overview")) $("home-overview").replaceChildren(...overviewCards());
  if ($("home-events")) $("home-events").replaceChildren(...eventRows());
  updateParityStatus();
  updateRunnerStatus();
  updateMediaStatus();
  updateAgentRegistryStatus();
  void refreshAccounts();
}

async function changeSession(action) {
  if (state.sessionBusy) return;
  if (action === "stop-all" && !window.confirm(t("session.confirm"))) return;
  state.sessionBusy = `btn-${action}`;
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
  $("btn-pause").setAttribute("aria-busy", "true");
  try {
    await api(`/api/runner/${mode}`, { method: "POST", body: {} });
    toast(t(mode === "pause" ? "actions.paused" : "actions.resumed"));
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
  }
  $("btn-pause").removeAttribute("aria-busy");
  await refreshStatus();
}

// ----- sections -----
function metricCard(section, value, label) {
  return el("section", { class: "card", "data-card": section },
    el("h2", {}, icon(section), t(`nav.${section}`)),
    el("div", { class: "metric", text: value }),
    el("p", { class: "metric-detail", text: label }));
}

function overviewCards() {
  const data = state.status;
  if (!data || data.error) return [el("p", { class: "card empty", text: t(data?.error ? "status.error" : "status.loading") })];
  const up = data.services.filter((service) => service.state === "ready").length;
  const ready = data.agents.filter((agent) => ["ok", "running"].includes(agent.state)).length;
  const pending = data.runners.reduce((sum, runner) => sum + runner.counts.pending, 0);
  const failed = data.runners.reduce((sum, runner) => sum + runner.counts.failed, 0);
  return [
    metricCard("services", `${up} / ${data.services.length}`, t("layout.servicesReady")),
    metricCard("agents", `${ready} / ${data.agents.length}`, t("layout.agentsReady")),
    metricCard("runner", pending, t("layout.queueSummary", { failed })),
  ];
}

function rememberEvents(status) {
  const previous = state.previousStatus;
  state.previousStatus = status;
  const changes = [];
  if (!previous) {
    changes.push({ key: "layout.firstStatus" });
  } else {
    for (const service of status.services) {
      const before = previous.services.find(({ id }) => id === service.id);
      if (before?.state !== service.state) changes.push({ name: service.name, key: serviceLabel(service) });
    }
    for (const runner of status.runners) {
      const before = previous.runners.find(({ home }) => home === runner.home);
      if (before?.status !== runner.status || before?.task !== runner.task) {
        changes.push({ name: runner.name, key: `runner.${runner.status}`, task: runner.task });
      }
    }
  }
  state.events = [...changes.map((change) => ({ ...change, time: status.time })), ...state.events].slice(0, 5);
}

function eventRows() {
  if (!state.events.length) return [el("p", { class: "empty", text: t("layout.noEvents") })];
  return [el("ul", { class: "event-list" }, state.events.map(({ name, key, task, time }) =>
    el("li", { class: "status-row" },
      el("span", { text: [name, t(key), task].filter(Boolean).join(" · ") }),
      el("time", { datetime: time, text: timeText(time) }))))];
}

function homeView() {
  const shortcuts = ["chat", "services", "runner"].filter((id) => visibleSections().some((section) => section.id === id));
  return [el("div", { class: "cards", id: "home-overview" }, overviewCards()),
    el("div", { class: "parity-grid home-grid" },
      el("section", { class: "card" }, el("h2", { text: t("layout.next") }),
        shortcuts.length ? el("div", { class: "parity-actions" }, shortcuts.map((id, index) =>
          el("a", { class: `btn${index === 0 ? " primary" : ""}`, href: `#${id}` },
            t(`layout.next.${id}`), icon("arrow"))))
          : el("p", { class: "empty", text: t("layout.noShortcuts") })),
      el("section", { class: "card" }, el("h2", { text: t("layout.events") }),
        el("p", { class: "help", text: t("layout.eventsHint") }),
        el("div", { id: "home-events" }, eventRows()))), homeActions()];
}

function renderSection() {
  const id = state.section;
  $("section-title").textContent = t(`nav.${id}`);
  $("section-description").textContent = t(`layout.section.${id}`);
  document.title = `${t(`nav.${id}`)} — AZ AI Center`;
  const views = { home: homeView, settings: settingsView, ...parityViews, runner: runnerView,
    schedule: () => workView("schedule"), decisions: () => workView("decisions"), accounts: accountsView, models: modelsView, setup: setupView, doctor: doctorView, backups: backupsView, profiles: () => [profilesView()], updates: updatesView,
    chat: () => mediaView("chat"), images: () => mediaView("images") };
  const view = views[id]();
  if (solo) view.push(el("p", {}, el("a", { href: `/#${id}`, target: "_blank", rel: "noopener noreferrer", class: "btn", text: t("solo.back") })));
  $("section-body").replaceChildren(...view);
  document.body.dataset.section = id;
  updateParityStatus();
  updateRunnerStatus();
  updateMediaStatus();
  updateAgentRegistryStatus();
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
  $("nav-toggle").addEventListener("click", () => {
    document.body.dataset.nav = document.body.dataset.nav === "collapsed" ? "expanded" : "collapsed";
    updateNavigationToggle();
  });
  document.querySelector(".skip-link").addEventListener("click", (event) => {
    event.preventDefault();
    $("content").focus();
  });
  setupTooltips();
  document.querySelectorAll("[data-icon]").forEach((node) => node.replaceChildren(icon(node.dataset.icon)));
  [state.ui, state.parity, state.profiles] = await Promise.all([
    api("/api/ui"), api("/api/parity"), api("/api/profiles").catch(() => null),
  ]);
  $("profile-picker").addEventListener("change", (event) => void changeProfile("switch", { id: event.target.value }));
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
  setInterval(pollBackupStatus, 10000);
}

start().catch((error) => {
  document.body.textContent = `AZ AI Center: ${error.message}`;
});
