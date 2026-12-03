"use strict";

const sw = (key, vars) => t(`setup.${key}`, vars);

function setupView() {
  const rows = el("div", { id: "setup-list", "aria-busy": "true" });
  const options = el("div", { id: "setup-options" });
  const feedback = el("p", { role: "status", class: "help" });
  const refresh = el("button", { type: "button", class: "btn", text: sw("check"), onclick: load });
  const resume = el("p", { class: "help" });
  const title = el("h2", { id: "setup-plan-title" });
  const commands = el("pre", { class: "setup-commands", tabindex: "0" });
  const explanation = el("p", { class: "help" });
  const acknowledge = el("input", { type: "checkbox", onchange: () => { confirm.disabled = !acknowledge.checked; } });
  const admin = el("label", { class: "check", hidden: true }, acknowledge, sw("admin"));
  const confirm = el("button", { type: "button", class: "btn primary", onclick: run });
  const close = el("button", { type: "button", class: "btn", text: sw("close"), onclick: () => dialog.close() });
  const dialog = el("dialog", { class: "card setup-dialog", "aria-labelledby": title.id },
    title, explanation, commands, admin, el("div", { class: "parity-actions" }, close, confirm));
  let pending = null;
  let checking = false;

  function renderRow(row) {
    const name = sw(`step.${row.id}`);
    const { details } = row;
    const status = { ok: "✔", missing: "✘", warning: "⚠" }[row.state];
    const message = el("p", { class: "setup-status", "data-state": row.state, text: `${status} ${sw(`status.${row.status}`)}` });
    if (row.id === "wsl" && details.windows) {
      message.append(el("small", { text: `Windows ${details.windows}${details.distro ? ` · ${details.distro} · WSL ${details.generation}` : ""}` }));
    }
    if (row.id === "base" && details.missing.length) {
      message.append(el("small", { text: details.missing.join(", ") }));
    }
    if (row.id === "ollama") {
      message.append(el("small", { text: details.using_gpu ? sw("gpuActive") : details.gpu
        ? sw("gpuDetected", { count: details.gpu }) : sw("gpuUnknown") }));
    }
    let files;
    if (row.id === "kit") {
      if (details.missing) message.append(el("small", { text: sw("kitMissing", { count: details.missing }) }));
      if (details.files?.length) files = el("ul", {}, details.files.map((file) =>
        el("li", {}, el("span", { text: `${file.file} · ${sw(`status.${file.status}`)}` }),
          file.diff ? el("pre", { class: "setup-commands", text: file.diff, tabindex: "0" }) : null)));
    }
    const actions = el("div", { class: "parity-actions" },
      el("a", { href: row.source, target: "_blank", rel: "noopener noreferrer", text: sw("source") }));
    actions.prepend(el("button", { class: "btn", type: "button", text: sw("check"), onclick: load }));
    if (row.action) {
      actions.prepend(
        el("button", { class: "btn primary", type: "button", text: sw(row.action), onclick: (event) => preview(row, event.currentTarget) }),
        el("button", { class: "btn", type: "button", text: sw("show"), onclick: (event) => preview(row, event.currentTarget, true) }));
    }
    return el("article", { class: "setup-row", "data-step": row.id }, el("div", {},
      el("h3", { text: name }), message, files), actions);
  }

  async function load() {
    if (checking) return;
    checking = refresh.disabled = true;
    rows.setAttribute("aria-busy", "true");
    feedback.textContent = sw("checking");
    try {
      const result = await api("/api/setup/check");
      const required = result.steps.filter((row) => !row.optional && !(row.id === "wsl" && row.status === "na"));
      rows.replaceChildren(...required.map(renderRow));
      options.replaceChildren(...result.steps.filter(({ optional }) => optional).map(renderRow));
      resume.textContent = result.resume ? sw("resume", { step: sw(`step.${result.resume}`) }) : sw("ready");
      feedback.textContent = "";
    } catch {
      feedback.textContent = sw("checkError");
    } finally {
      checking = refresh.disabled = false;
      rows.setAttribute("aria-busy", "false");
    }
  }

  async function preview(row, button, showOnly = false) {
    button.disabled = true;
    try {
      const plan = await api("/api/setup/plan", { method: "POST", body: { step: row.id, action: row.action } });
      if (plan.status === "already-ready") return await load();
      pending = plan;
      title.textContent = sw(`step.${row.id}`);
      commands.textContent = plan.command;
      explanation.textContent = plan.action === "update" ? sw("kitBackup") : plan.model ? sw("download", { model: plan.model, size: modelBytes(plan.size), path: plan.path })
        : row.id === "git" ? sw("identity") : plan.admin ? sw("wslHint")
        : row.id === "ollama" && plan.action === "install" ? sw("ollamaInstaller") : sw("terminal");
      admin.hidden = showOnly || !plan.admin;
      confirm.hidden = showOnly;
      acknowledge.checked = false;
      confirm.disabled = plan.admin;
      confirm.textContent = sw(plan.action === "update" ? "update" : "confirm");
      if (rows.isConnected) dialog.showModal();
    } catch (error) {
      feedback.textContent = error.message || sw("commandError");
    } finally {
      button.disabled = false;
    }
  }

  async function run() {
    const { step, action, approval } = pending;
    confirm.disabled = true;
    try {
      await api("/api/setup/run", { method: "POST", body: { step, action, approval, admin: acknowledge.checked } });
      dialog.close();
      feedback.textContent = sw("opened");
    } catch {
      if (dialog.open) dialog.close();
      feedback.textContent = sw("openError");
    }
  }

  queueMicrotask(load);
  return [
    el("section", { class: "card" }, el("div", { class: "parity-actions" }, refresh), resume, feedback, rows),
    el("section", { class: "card" }, el("h2", { text: sw("optional") }), options),
    dialog,
  ];
}
