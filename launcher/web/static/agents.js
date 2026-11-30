"use strict";

const ar = (key, values) => t(`registry.${key}`, values);

function agentRegistryView() {
  const host = el("section", { class: "card", id: "agent-registry", "aria-busy": "true" },
    el("h2", { text: ar("title") }), el("p", { role: "status", text: t("status.loading") }));
  void refreshAgentRegistry(host);
  return host;
}

async function refreshAgentRegistry(host = $("agent-registry")) {
  if (!host) return;
  try {
    renderAgentRegistry(host, await api("/api/agents/status"));
  } catch (error) {
    host.removeAttribute("aria-busy");
    const message = t("actions.failed", { error: error.message });
    if (host.lastElementChild?.getAttribute("role") === "status") host.lastElementChild.textContent = message;
    toast(message);
  }
}

function registryInput(label, input) {
  return el("label", { class: "parity-field" }, el("span", { text: ar(label) }), input);
}

function registryEditor(agent, roles, save) {
  const custom = !agent || !["claude", "codex", "qwen", "comfyui", "deepseek"].includes(agent.id);
  const text = (value, options = {}) => el("input", { type: "text", maxlength: 200, value: value || "", ...options });
  const id = text(agent?.id, { required: true, pattern: "[a-z][a-z0-9\\-]*", maxlength: 32, disabled: !!agent });
  const title = text(agent?.title, { required: true });
  const model = text(agent?.model, { placeholder: agent?.id === "deepseek" ? "deepseek-flash / deepseek-v4-pro" : "" });
  const enabled = el("input", { type: "checkbox", checked: !!agent?.enabled });
  const local = el("input", { type: "checkbox", checked: !!agent?.local });
  const type = optionList([["command", ar("command")], ["api", ar("api")]], agent?.backend || "command");
  const key = text(agent?.api_key_env, { placeholder: "PROVIDER_API_KEY" });
  const url = text(agent?.base_url, { placeholder: "https://example.com/v1" });
  const command = (field) => el("textarea", { rows: 2, spellcheck: false, maxlength: 4096 },
    agent?.[field]?.length ? JSON.stringify(agent[field]) : "");
  const interactive = command("interactive_argv");
  const unattended = command("argv");
  const markers = el("textarea", { rows: 2, maxlength: 4096 }, (agent?.limit_markers || []).join("\n"));
  const checks = roles.map((role) => el("input", { type: "checkbox", value: role, checked: agent?.roles.includes(role) }));
  const commandFields = el("div", { class: "settings-editor" }, registryInput("interactive", interactive),
    registryInput("unattended", unattended), el("p", { class: "help", text: ar("commandHelp") }),
    el("label", { class: "parity-check" }, local, ar("local")));
  const apiFields = registryInput("baseUrl", url);
  const updateType = () => { commandFields.hidden = type.value !== "command"; apiFields.hidden = type.value !== "api"; };
  type.addEventListener("change", updateType);
  updateType();
  const form = el("form", { class: "settings-editor", onsubmit: (event) => {
    event.preventDefault();
    const values = { model: model.value.trim(), enabled: enabled.checked };
    if (custom) {
      Object.assign(values, { title: title.value.trim(), backend: type.value, local: type.value === "command" && local.checked,
        roles: checks.filter((input) => input.checked).map((input) => input.value),
        api_key_env: key.value.trim(), base_url: type.value === "api" ? url.value.trim() : "",
        limit_markers: markers.value.split("\n").map((line) => line.trim()).filter(Boolean) });
      try {
        values.argv = type.value === "command" && unattended.value.trim() ? JSON.parse(unattended.value) : [];
        values.interactive_argv = type.value === "command" && interactive.value.trim() ? JSON.parse(interactive.value) : [];
      } catch {
        toast(ar("commandHelp"));
        return;
      }
    }
    save("save", { id: id.value.trim(), values }, event.submitter, id.value.trim());
  } }, custom ? [registryInput("id", id), registryInput("name", title), registryInput("adapter", type),
    commandFields, apiFields, registryInput("credential", key), el("p", { class: "help", text: ar("credentialHelp") }),
    registryInput("markers", markers),
    el("fieldset", { class: "settings-choices" }, el("legend", { text: ar("roles") }),
      checks.map((input) => el("label", { class: "parity-check" }, input, ar(`role.${input.value}`))))] : null,
  registryInput("model", model), el("label", { class: "parity-check" }, enabled, ar("enabled")),
  el("button", { type: "submit", class: "btn", text: p("save") }));
  return form;
}

function renderAgentRegistry(host, data, focus) {
  host.removeAttribute("aria-busy");
  for (const agent of data.agents) {
    if (!["claude", "codex", "qwen"].includes(agent.id) || !host.isConnected) continue;
    const button = document.querySelector(`[data-action="${agent.id}"]`);
    if (button) button.disabled = !agent.interactive;
  }
  const order = data.agents.map(({ id }) => id);
  async function save(action, body, button, ident, direction) {
    if (host.getAttribute("aria-busy") === "true") return;
    host.setAttribute("aria-busy", "true");
    button.disabled = true;
    try {
      const result = await api(`/api/agents/${action}`, { method: "POST", body });
      renderAgentRegistry(host, result, ident && { ident, direction });
      toast(t("settings.saved"));
      void refreshStatus();
    } catch (error) {
      toast(t("actions.failed", { error: error.message }));
    } finally {
      button.disabled = false;
      host.removeAttribute("aria-busy");
    }
  }
  const prefs = data.preferences;
  const enableSwitch = el("input", { type: "checkbox", checked: prefs.auto_switch });
  const allowPaid = el("input", { type: "checkbox", checked: prefs.allow_critical_paid });
  const numeric = (value, min, max) => el("input", { type: "number", required: true, min, max, value });
  const cooldown = numeric(prefs.cooldown_seconds, 0, 604800);
  const attempts = numeric(prefs.max_attempts, 1, 100);
  host.replaceChildren(el("h2", { text: ar("title") }),
    el("p", { class: "help", text: ar("orderHelp") }),
    el("p", { class: "help", role: "note" }, ar("paidWarning"), " ",
      state.ui.sections.accounts ? el("a", { href: solo ? "/#accounts" : "#accounts", text: t("nav.accounts") }) : null),
    el("form", { class: "settings-editor", onsubmit: (event) => {
      event.preventDefault();
      const changes = { auto_switch: enableSwitch.checked, allow_critical_paid: allowPaid.checked,
        cooldown_seconds: Number(cooldown.value), max_attempts: Number(attempts.value) };
      save("preferences", changes, event.submitter);
    } }, el("label", { class: "parity-check" }, enableSwitch, ar("switch")),
    el("div", { class: "parity-grid" }, registryInput("cooldown", cooldown), registryInput("attempts", attempts)),
    el("label", { class: "parity-check" }, allowPaid, ar("criticalPaid")),
    el("button", { type: "submit", class: "btn", text: p("save") })),
    el("ul", { class: "agent-registry-list" }, data.agents.map((agent, index) => {
      const label = agent.title || agent.id;
      const name = ["claude", "codex", "qwen", "comfyui"].includes(agent.id) ? agent.id === "comfyui" ? "ComfyUI" :
        p(agent.id) : label;
      const move = (delta, action, arrow) => el("button", { type: "button", class: "btn",
        disabled: index + delta < 0 || index + delta >= order.length, "data-move": action,
        "aria-label": ar(action, { name }), title: ar(action, { name }),
        text: arrow, onclick: (event) => {
          const next = [...order];
          [next[index], next[index + delta]] = [next[index + delta], next[index]];
          save("order", { order: next }, event.currentTarget, agent.id, action);
        } });
      const status = () => {
        const observed = state.status?.agents?.find(({ id }) => id === agent.id);
        return (agent.state === "ready" && observed?.state && observed.state !== "off") ? observed.state : agent.state;
      };
      return el("li", { "data-agent": agent.id }, el("div", { class: "agent-registry-row" },
        el("strong", { text: name }), el("span", { class: "muted", "data-registry-state": agent.state, text: t(`agent.${status()}`) }),
        agent.paid ? el("span", { class: "agent-paid", text: ar("paid") }) : null,
        actions(move(-1, "up", "↑"), move(1, "down", "↓"),
          agent.interactive && !["claude", "codex", "qwen"].includes(agent.id) ? el("button", {
            type: "button", class: "btn", text: ar("launch"),
            onclick: (event) => perform("agent", "registered", { id: agent.id, path: $("parity-project").value }, event.currentTarget),
          }) : null)),
        el("p", { class: "help", text: agent.roles.map((role) => ar(`role.${role}`)).join(" · ") }),
        el("details", {}, el("summary", { text: ar("edit", { name }) }), registryEditor(agent, data.roles, save)));
    })),
    el("details", {}, el("summary", { text: ar("add") }), registryEditor(null, data.roles, save)));
  if (focus) {
    const row = host.querySelector(`[data-agent="${CSS.escape(focus.ident)}"]`);
    const next = focus.direction && row?.querySelector(`[data-move="${focus.direction}"]:enabled`);
    (next || row?.querySelector("summary"))?.focus();
  }
}

function updateAgentRegistryStatus() {
  for (const row of document.querySelectorAll("#agent-registry [data-agent]")) {
    const label = row.querySelector("[data-registry-state]");
    const observed = state.status?.agents?.find(({ id }) => id === row.dataset.agent);
    const current = label.dataset.registryState;
    const value = current === "ready" && observed && observed.state !== "off" ? observed.state : current;
    label.textContent = t(`agent.${value}`);
    label.title = observed?.retry_at ? t("agent.until", { time: timeText(observed.retry_at) }) : "";
  }
}
