"use strict";

const dr = (key, vars) => t(`doctor.${key}`, vars);
const DOCTOR_GROUPS = ["system", "tools", "accounts", "ollama", "services", "runner", "queue", "settings", "shortcuts", "version", "kit"];
const DOCTOR_RANK = { problem: 0, warning: 1, info: 2, ok: 3 };
const DOCTOR_MARK = { problem: "✘", warning: "⚠", info: "ℹ", ok: "✔" };

function doctorView() {
  const summary = el("p", { id: "doctor-summary", class: "doctor-summary", role: "status" });
  const groups = el("div", { id: "doctor-groups", "aria-busy": "true" });
  const feedback = el("p", { id: "doctor-feedback", class: "help", role: "status" });
  const refresh = el("button", { type: "button", class: "btn primary", text: dr("run"), onclick: load });
  const save = el("button", { type: "button", class: "btn", id: "doctor-save", text: dr("save"), onclick: saveReport });
  const folder = el("button", { type: "button", class: "btn", id: "doctor-open-reports", text: dr("openReports"), hidden: true, onclick: openReports });
  const title = el("h2", { id: "doctor-confirm-title", text: dr("confirmTitle") });
  const explanation = el("p", { class: "help" });
  const command = el("pre", { id: "doctor-command", class: "setup-commands", tabindex: "0" });
  const confirm = el("button", { type: "button", class: "btn primary", text: dr("confirm"), onclick: () => runFix(pending, true) });
  const cancel = el("button", { type: "button", class: "btn", text: dr("cancel"), onclick: () => dialog.close() });
  const dialog = el("dialog", { class: "card setup-dialog", id: "doctor-dialog", "aria-labelledby": title.id },
    title, explanation, el("p", { class: "help", text: dr("commandLabel") }), command, el("div", { class: "parity-actions" }, cancel, confirm));
  let pending = null;
  let busy = false;

  function failure(error) {
    const known = ["confirm", "command", "not-ready", "still-running", "unknown-fix", "filesystem", "terminal", "open", "disabled"];
    return dr(known.includes(error.message) ? `error.${error.message}` : "error.generic");
  }

  function fixButton(row) {
    const { fix } = row;
    if (!fix) return null;
    if (fix.kind === "open") {
      return el("button", { type: "button", class: "btn", "data-fix": fix.id,
        text: dr("open", { section: t(`nav.${fix.section}`) }), onclick: () => { location.hash = fix.section; } });
    }
    return el("button", { type: "button", class: fix.kind === "auto" ? "btn primary" : "btn", "data-fix": fix.id,
      text: dr(fix.kind === "auto" ? "fix" : "fixConfirm"),
      onclick: () => (fix.kind === "auto" ? runFix(row, false) : ask(row)) });
  }

  function renderRow(row) {
    const text = el("div", { class: "doctor-text" },
      el("h3", { class: "doctor-title", "data-state": row.state, text: `${DOCTOR_MARK[row.state]} ${dr(`f.${row.id}.title`, row.vars)}` }));
    if (row.state !== "ok") text.append(el("p", { class: "help doctor-why", text: dr(`f.${row.id}.why`, row.vars) }));
    const button = fixButton(row);
    return el("article", { class: "setup-row doctor-row", "data-id": row.id, "data-state": row.state },
      text, button ? el("div", { class: "parity-actions" }, button) : null);
  }

  function render(result) {
    const { counts } = result;
    summary.dataset.state = counts.problem ? "problem" : counts.warning ? "warning" : "ok";
    summary.textContent = counts.problem || counts.warning ? dr("summary", counts) : dr("allGood", counts);
    const cards = DOCTOR_GROUPS.map((group) => {
      const rows = result.findings.filter((row) => row.check === group)
        .sort((a, b) => DOCTOR_RANK[a.state] - DOCTOR_RANK[b.state]);
      if (!rows.length) return null;
      return el("section", { class: "card doctor-group", "data-group": group },
        el("h2", { text: dr(`group.${group}`) }), ...rows.map(renderRow));
    });
    groups.replaceChildren(...cards.filter(Boolean));
  }

  async function load() {
    if (busy) return;
    busy = refresh.disabled = true;
    groups.setAttribute("aria-busy", "true");
    feedback.textContent = dr("checking");
    try {
      render(await api("/api/doctor/check"));
      feedback.textContent = "";
    } catch (error) {
      feedback.textContent = failure(error);
    } finally {
      busy = refresh.disabled = false;
      groups.setAttribute("aria-busy", "false");
    }
  }

  function ask(row) {
    pending = row;
    explanation.textContent = `${dr(`f.${row.id}.title`, row.vars)}. ${dr(`f.${row.id}.why`, row.vars)}`;
    command.textContent = row.fix.command;
    if (groups.isConnected) dialog.showModal();
  }

  async function runFix(row, confirmed) {
    if (!row) return;
    confirm.disabled = true;
    feedback.textContent = dr("fixing");
    try {
      const result = await api("/api/doctor/fix", { method: "POST", body: { fix: row.fix.id, confirmed } });
      if (dialog.open) dialog.close();
      feedback.textContent = dr(result.status === "already-ok" ? "alreadyOk" : result.status === "opened" ? "terminal" : "fixed");
      busy = false;
      await load();
      feedback.textContent = dr(result.status === "already-ok" ? "alreadyOk" : result.status === "opened" ? "terminal" : "fixed");
    } catch (error) {
      if (dialog.open) dialog.close();
      feedback.textContent = failure(error);
    } finally {
      confirm.disabled = false;
    }
  }

  async function saveReport() {
    save.disabled = true;
    feedback.textContent = dr("saving");
    try {
      const result = await api("/api/doctor/report", { method: "POST", body: {} });
      feedback.textContent = dr("saved", { path: result.path });
      folder.hidden = false;
    } catch (error) {
      feedback.textContent = failure(error);
    } finally {
      save.disabled = false;
    }
  }

  async function openReports() {
    try {
      await api("/api/doctor/open-reports", { method: "POST", body: {} });
    } catch (error) {
      feedback.textContent = failure(error);
    }
  }

  queueMicrotask(load);
  return [
    el("section", { class: "card" }, summary, el("p", { class: "help", text: dr("intro") }),
      el("div", { class: "parity-actions" }, refresh, save, folder), feedback),
    groups,
    dialog,
  ];
}
