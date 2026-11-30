"use strict";

const stackButtons = ["only-ollama", "start", "all", "restart", "stop"];
const localApps = [
  ["open-webui", "only-chat", 3001, "/"],
  ["comfyui", "images-async", 8190, "/"],
  ["n8n", "only-n8n", 5678, "/"],
  ["searxng", "only-search", 8888, "/"],
  ["qdrant", "only-qdrant", 6333, "/dashboard"],
  ["litellm", "only-litellm", 4000, "/ui/"],
  ["mcp", "only-mcp", 8010, "/docs"],
];
const skillCards = [
  ["kit", ["sources", "status", "enable", "disable", "migrate"]],
  ["add", ["add-folder", "add-git", "custom"]],
  ["manage", ["enable-source", "disable-source", "update-source", "rollback", "license", "remove-source", "remove-custom"]],
  ["projectSkills", ["select", "preview"]],
];
const skillFields = {
  "add-folder": ["name", "path", "copy"],
  "add-git": ["name", "git", "ref"],
  custom: ["skill", "dir", "copy"],
  select: ["provider", "skill"],
  preview: ["provider"],
  "remove-custom": ["skill"],
  "enable-source": ["name"],
  "disable-source": ["name"],
  "update-source": ["name"],
  rollback: ["name"],
  license: ["name"],
  "remove-source": ["name"],
};

function serviceLabel(service) {
  return service.state === "ready" ? "parity.ready" : service.up ? "parity.waiting" : "status.down";
}

function p(key, vars) {
  return t(`parity.${key}`, vars);
}

function actionButton(key, onClick, attrs = {}) {
  return el("button", { type: "button", class: "btn", text: p(key), onclick: onClick, ...attrs });
}

function card(key, ...children) {
  return el("section", { class: "card parity-card" }, el("h2", { text: p(key) }), ...children);
}

function actions(...children) {
  return el("div", { class: "parity-actions" }, ...children);
}

function optionList(entries, value, attrs = {}) {
  return el("select", attrs, entries.map(([key, label]) =>
    el("option", { value: key, selected: key === value }, label)));
}

function inputField(key, node, help) {
  const label = el("label", { class: "parity-field" }, el("span", { text: p(key) }), node);
  if (help) {
    const id = `${node.id}-help`;
    node.setAttribute("aria-describedby", id);
    label.append(el("small", { class: "help", id, "aria-hidden": "true", text: help }));
  }
  return label;
}

function reportBox() {
  return el("section", { id: "parity-result", class: "card parity-card", "aria-label": p("result") },
    el("div", { class: "parity-actions" },
      el("p", { id: "parity-message", role: "status", class: "muted" }),
      actionButton("copyReport", async () => {
        try {
          await navigator.clipboard.writeText($("parity-output").textContent);
          toast(p("copied"));
        } catch (error) {
          toast(t("actions.failed", { error: error.message }));
        }
      }, { id: "parity-copy", hidden: true })),
    el("pre", { id: "parity-output", tabindex: "0", hidden: true }),
    el("div", { id: "parity-extra" }));
}

function showReport(box, message, output = "", failed = false) {
  const status = box.querySelector("#parity-message");
  const text = box.querySelector("#parity-output");
  status.textContent = message;
  status.classList.toggle("parity-error", failed);
  text.textContent = output;
  text.hidden = !output;
  box.querySelector("#parity-copy").hidden = !output;
  box.querySelector("#parity-extra").replaceChildren();
}

async function perform(group, action, body = {}, button, callback) {
  const box = $("parity-result");
  if (box.getAttribute("aria-busy") === "true") return;
  box.setAttribute("aria-busy", "true");
  if (button) {
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
  }
  showReport(box, p("working"));
  try {
    const result = await api(`/api/parity/${group}`, { method: "POST", body: { action, ...body } });
    showReport(box, p("complete"), result.output);
    if (result.project && !result.canceled) state.parity.project = result.project;
    if (callback) callback(result);
    if (box.isConnected && result.output) box.scrollIntoView({ block: "nearest" });
  } catch (error) {
    showReport(box, p("failed"), error.message, true);
    if (box.isConnected) box.scrollIntoView({ block: "nearest" });
  } finally {
    if (button) {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
    box.setAttribute("aria-busy", "false");
    await refreshStatus();
  }
}

function stackButton(action, app) {
  return actionButton(action, async (event) => {
    const box = $("parity-result");
    if (box.getAttribute("aria-busy") === "true") return;
    if (["stop", "restart"].includes(action) && !window.confirm(p(`${action}Confirm`))) return;
    // Cookies are scoped to host, not port. Use the other loopback hostname
    // so the launcher cookie is not sent to a service in the new window.
    const serviceHost = location.hostname === "localhost" ? "127.0.0.1" : "localhost";
    const url = app ? `http://${serviceHost}:${app[2]}${app[3]}` : "";
    // Browsers require the gesture to open a new window. Give it a destination
    // only after the loopback service health check succeeds.
    const popup = app ? window.open("about:blank", "_blank") : null;
    let opened = false;
    if (popup) popup.opener = null;
    await perform("stack", action, {}, event.currentTarget, () => {
      if (app) {
        if (popup && !popup.closed) {
          popup.location.replace(url);
          opened = true;
        }
        box.querySelector("#parity-extra").append(el("a", {
          href: url, rel: "noopener noreferrer", target: "_blank", class: "btn", text: p("openApp"),
        }));
      }
    });
    if (popup && !opened) popup.close();
  }, { "data-action": action, class: `btn${["stop", "restart"].includes(action) ? " danger" : action === "start" ? " primary" : ""}` });
}

function homeActions() {
  return el("div", { id: "home-actions", class: "parity-grid" },
    card("diagnostics", actions(stackButton("status"), stackButton("logs"),
      actionButton("launcherLog", (event) => perform("desktop", "launcher-log", {}, event.currentTarget)))),
    card("guide", el("details", {},
      el("summary", { text: p("guideRead") }),
      ["guideControl", "guideAgents", "guideLanguage", "guideImages", "guideApps", "guideUse"].map((key) =>
        el("p", { text: p(key) })))),
    reportBox());
}

function servicesView() {
  const table = el("table", { class: "status-table", "aria-label": t("status.services") },
    el("thead", {}, el("tr", {}, ["service", "state", "port"].map((column) =>
      el("th", { scope: "col", text: t(`layout.${column}`) })))),
    el("tbody", { id: "parity-service-status" }, servicePlaceholder("status.loading")));
  return [
    el("div", { class: "parity-grid" },
      card("stack", actions(...stackButtons.slice(0, 3).map((action) => stackButton(action))), table,
        dangerZone(...stackButtons.slice(3).map((action) => stackButton(action)))),
      card("applications", actions(
        ...localApps.map((app) => stackButton(app[1], app)),
        ...["aider", "continue"].map((action) =>
          actionButton(action, (event) => launchAgent(action, defaultProject(), event.currentTarget)))))),
    reportBox(),
  ];
}

function dangerZone(...controls) {
  return el("div", { class: "danger-zone" },
    el("p", { text: t("layout.interrupt") }), actions(...controls));
}

function servicePlaceholder(key) {
  return el("tr", {}, el("td", { colspan: 3, class: "muted", text: t(key) }));
}

function checkWithHelp(input, label, help) {
  const hint = `${input.id}-help`;
  input.setAttribute("aria-describedby", hint);
  return el("div", {},
    el("label", { class: "parity-check" }, input, el("span", { text: label })),
    el("p", { id: hint, class: "help", text: help }));
}

function defaultProject() {
  return state.ui.defaults.folder || state.parity.project;
}

function projectEditor() {
  const input = el("input", { id: "parity-project", type: "text", value: defaultProject() });
  const update = (result) => { if (!result.canceled) input.value = result.project; };
  return el("div", { class: "parity-project" }, inputField("project", input),
    actions(actionButton("pickFolder", (event) => perform("desktop", "folder", {}, event.currentTarget, update)),
      actionButton("saveFolder", (event) => perform("desktop", "project", { path: input.value }, event.currentTarget, update))));
}

function launchAgent(action, path, button, full = false, local = false) {
  return perform("agent", action, { path, full, local }, button, (result) => {
    if ($("parity-project") && result.project) $("parity-project").value = result.project;
  });
}

function agentSettings() {
  const form = el("div", { class: "parity-fields" });
  for (const [key, value] of Object.entries(state.parity.settings)) {
    const input = key === "AGENT_ORDER" ? el("input", { type: "text", value }) :
      optionList([["on", p("on")], ["off", p("off")]], value, { id: `agent-setting-${key}` });
    form.append(el("div", { class: "parity-setting" }, inputField(key, input, key === "AGENT_ORDER" ? null : t(`layout.help.${key}`)),
      actionButton("save", (event) => perform("agent", "setting", { key, value: input.value }, event.currentTarget,
        () => { state.parity.settings[key] = input.value; }))));
  }
  return form;
}

function agentsView() {
  const full = el("input", { type: "checkbox", id: "parity-full", checked: state.ui.defaults.permissions === "full",
    onchange: () => { if (full.checked && !window.confirm(p("fullConfirm"))) full.checked = false; } });
  const local = el("input", { type: "checkbox", id: "parity-local" });
  const start = (action, event) => {
    const localForTask = action === "auto" && local.checked;
    if (action === "auto") local.checked = false;
    return launchAgent(action, $("parity-project").value, event.currentTarget, full.checked, localForTask);
  };
  return [
    el("div", { class: "parity-grid" },
      card("launch", projectEditor(),
        el("div", { class: "agent-options" },
          checkWithHelp(full, p("full"), t("layout.fullHelp")),
          checkWithHelp(local, p("allowQwen"), t("layout.qwenHelp"))),
      actions(...["auto", "claude", "codex", "qwen"].map((name) =>
        actionButton(name, (event) => start(name, event), { "data-action": name, class: name === "auto" ? "btn primary" : "btn" })))),
      card("agentSettings", agentSettings(),
        actionButton("localAI", (event) => {
          const value = state.status?.local_ai === "on" ? "off" : "on";
          if (value === "off" && !window.confirm(p("localConfirm"))) return;
          return perform("agent", "local", { value }, event.currentTarget);
        }, { id: "parity-local-toggle", "aria-describedby": "local-toggle-help", title: t("layout.localHelp") }),
        el("p", { id: "local-toggle-help", class: "help", text: t("layout.localHelp") })),
      state.parity.windows ? card("signInStartup",
        actions(...["status", "on", "off"].map((option) =>
          actionButton({ status: "check", on: "enableStartup", off: "disableStartup" }[option], (event) =>
            perform("desktop", option, {}, event.currentTarget, (result) => {
              const extra = $("parity-extra");
              if (extra) extra.textContent = p(result.startup);
            })))))
        : null),
    reportBox(),
  ];
}

function runnerView() {
  const runner = el("select", { id: "parity-runner", onchange: () => updateParityStatus() });
  const task = el("input", { id: "parity-retry", type: "text", list: "parity-failed" });
  const failed = el("datalist", { id: "parity-failed" });
  const runnerButton = (action) => actionButton(`runner.${action}`, (event) => {
    if (!runner.value) return;
    if (action === "stop" && !window.confirm(p("runner.stopConfirm"))) return;
    const selected = runner.value;
    return perform("runner", action, { runner: selected, task: task.value }, event.currentTarget, (result) => {
      if (!runner.isConnected || runner.value !== selected || !result.queue?.failed) return;
      failed.replaceChildren(...result.queue.failed.map((name) => el("option", { value: name })));
      $("parity-extra").append(el("dl", { class: "parity-queue" },
        ...["pending", "done", "failed"].flatMap((kind) => [
          el("dt", { text: p(`runner.${kind}`) }),
          el("dd", { text: result.queue[kind].join(", ") || "—" }),
        ])));
    });
  }, { "data-runner-action": action, class: action === "stop" ? "btn danger" : "btn" });
  return [
    card("queueLogs", inputField("runner.choose", runner),
      el("p", { id: "parity-runner-state", class: "muted" }),
      actions(...["start", "details", "pause", "resume", "detach", "open-pending", "open-logs"].map(runnerButton)),
      el("div", { class: "parity-setting" }, inputField("runner.failed", task), failed, runnerButton("retry")),
      dangerZone(runnerButton("stop"))),
    reportBox(),
  ];
}

function suggestedSkillName(value) {
  const leaf = value.replace(/[\\/]+$/, "").split(/[\\/:]/).pop();
  return leaf.toLowerCase().replace(/\.git$/, "").replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "").slice(0, 64).replace(/-+$/g, "");
}

function skillForm(entries) {
  const choice = optionList(entries.map((action) => [action, p(`skills.${action}`)]), entries[0]);
  const fields = el("div", { class: "parity-fields" });
  const redraw = () => fields.replaceChildren(...(skillFields[choice.value] || []).map((name) => {
    if (name === "copy") return el("label", { class: "parity-check" },
      el("input", { name, type: "checkbox", title: t("layout.copyHelp") }), p("skills.copy"));
    if (name === "provider") return inputField(`skills.${name}`,
      optionList([["codex", "Codex"], ["claude", "Claude"], ["qwen", "Qwen"], ["aider", "Aider"],
        ["continue", "Continue"], ["ollama", "Ollama"]], "codex", { name }));
    const input = el("input", { name, type: "text", required: true, value: name === "ref" ? "main" : undefined });
    const suggest = () => {
      const target = fields.querySelector(choice.value === "custom" ? "[name=skill]" : "[name=name]");
      if (target && !target.value) target.value = suggestedSkillName(input.value);
    };
    if (["path", "dir", "git"].includes(name)) input.addEventListener("change", suggest);
    const picker = ["path", "dir"].includes(name) ? actionButton("pickFolder", (event) =>
      perform("desktop", "select-folder", {}, event.currentTarget, (result) => {
        if (!result.canceled) {
          input.value = result.folder;
          suggest();
        }
      })) : null;
    return el("div", { class: "parity-setting" }, inputField(`skills.${name}`, input), picker);
  }));
  choice.addEventListener("change", () => {
    redraw();
    submit.classList.toggle("danger", ["remove-source", "remove-custom"].includes(choice.value));
  });
  redraw();
  const submit = el("button", { class: "btn", type: "submit", text: p("run") });
  return el("form", { class: "parity-fields", onsubmit: (event) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.currentTarget));
    if ("copy" in body) body.copy = true;
    if (["select", "preview"].includes(choice.value)) body.project = defaultProject();
    if (["remove-source", "remove-custom"].includes(choice.value) && !window.confirm(p("skills.removeConfirm"))) return;
    perform("skills", choice.value, body, event.submitter);
  } }, inputField("skills.action", choice), fields, submit);
}

function skillsView() {
  return [el("div", { class: "parity-grid" },
    ...skillCards.map(([title, entries]) => card(title, skillForm(entries)))), reportBox()];
}

function accountsView() {
  return [
    card("accounts", el("p", { text: p("authExplain") }), el("ul", { id: "parity-account-status" }),
      actions(...["limits", "probe"].map((action) => actionButton(action, (event) =>
        perform("accounts", action, {}, event.currentTarget))))),
    reportBox(),
  ];
}

function updateParityStatus() {
  const services = $("parity-service-status");
  if (!state.status || state.status.error) {
    if (services) services.replaceChildren(servicePlaceholder(state.status?.error ? "status.error" : "status.loading"));
    return;
  }
  if (services) services.replaceChildren(...(state.status.services.length ? state.status.services.map((service) =>
    el("tr", {}, el("td", { text: service.name }),
      el("td", { text: t(serviceLabel(service)), class: service.state === "ready" ? "state-ok" : service.up ? "state-warn" : "muted" }),
      el("td", { text: service.port }))) : [servicePlaceholder("layout.noServices")]));
  const account = $("parity-account-status");
  if (account) account.replaceChildren(...state.status.agents.map((agent) => agentChip(agent)));
  const local = $("parity-local-toggle");
  if (local) local.textContent = p("localState", { state: p(state.status.local_ai === "on" ? "on" : "off") });

  const runner = $("parity-runner");
  if (runner) {
    const list = state.status.runners;
    const selected = list.find((item) => item.home === runner.value) || list[0];
    const previous = [...runner.options].map((option) => option.value);
    if (JSON.stringify(previous) !== JSON.stringify(list.map((item) => item.home))) {
      runner.replaceChildren(...list.map((item) =>
        el("option", { value: item.home, text: item.name, selected: item === selected })));
    }
    $("parity-runner-state").textContent = selected ?
      `${t(`runner.${selected.status}`)} · ${t("runner.queue", selected.counts)}` : t("status.noRunners");
    const failed = $("parity-failed");
    if (failed.dataset.runner !== runner.value) {
      failed.dataset.runner = runner.value;
      failed.replaceChildren();
      $("parity-retry").value = "";
    }
    runner.disabled = !selected;
    document.querySelectorAll("[data-runner-action]").forEach((button) => {
      if ($("parity-result").getAttribute("aria-busy") !== "true") button.disabled = !selected;
    });
  }
}

const parityViews = { agents: agentsView, services: servicesView, runner: runnerView, skills: skillsView, accounts: accountsView };
