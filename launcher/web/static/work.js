"use strict";

const workRunners = {};

function workText(key, vars) {
  return t(`work.${key}`, vars);
}

function workField(label, control) {
  return el("label", { class: "parity-field" }, el("span", { text: workText(label) }), control);
}

function workView(section) {
  const picker = el("select", { id: `${section}-runner` });
  const rows = el("div", { class: "work-rows" });
  const note = el("p", { class: "muted", role: "status" });
  let generation = 0;
  const refresh = async () => {
    const request = ++generation;
    try {
      const { runners } = await api(`/api/${section}/runners`);
      if (request !== generation) return;
      const runner = runners.find((entry) => entry.home === workRunners[section])?.home || runners[0]?.home;
      rwOptions(picker, runners.map(({ home, name }) => [home, name]), runner);
      picker.disabled = !runner;
      if (!runner) {
        rows.replaceChildren();
        note.textContent = t("status.noRunners");
        return;
      }
      workRunners[section] = runner;
      const data = await api(`/api/${section}/list?runner=${encodeURIComponent(runner)}`);
      if (request !== generation) return;
      note.textContent = "";
      rows.replaceChildren(...(section === "schedule"
        ? [scheduleForm(runner, submit), ...scheduleRows(data.entries, submit, runner)]
        : decisionRows(data.decisions, submit, runner)));
    } catch {
      if (request === generation) {
        rows.replaceChildren();
        note.textContent = workText("failed");
      }
    }
  };
  const submit = async (action, body, button) => {
    button.disabled = true;
    try {
      await api(`/api/${section}/${action}`, { method: "POST", body });
      await refresh();
      toast(workText("saved"));
    } catch {
      note.textContent = workText("failed");
      button.disabled = false;
    }
  };
  picker.addEventListener("change", () => {
    rows.replaceChildren();
    workRunners[section] = picker.value;
    void refresh();
  });
  queueMicrotask(refresh);
  return [el("section", { class: "card" }, workField("runner", picker),
    el("button", { class: "btn", type: "button", text: workText("refresh"), onclick: refresh }), note), rows];
}

function scheduleForm(runner, submit) {
  const input = (id, attributes = {}) => el("input", { id: `schedule-${id}`, type: "text", ...attributes });
  const title = input("title", { maxlength: 160 });
  const folder = input("folder", { required: true, value: state.ui.defaults.folder || "" });
  const prompt = el("textarea", { id: "schedule-prompt", required: true, maxlength: 24000, rows: 3 });
  const goal = el("textarea", { id: "schedule-goal", required: true, maxlength: 6000, rows: 2 });
  const mode = optionList([["at", workText("once")], ["cron", workText("repeat")]], "at", { id: "schedule-mode" });
  const at = input("at", { type: "datetime-local", required: true });
  const cron = input("cron", { placeholder: "0 9 * * 1-5", maxlength: 128, disabled: true });
  const once = workField("at", at), repeat = workField("cron", cron);
  repeat.hidden = true;
  mode.addEventListener("change", () => {
    once.hidden = at.disabled = mode.value === "cron";
    repeat.hidden = cron.disabled = mode.value !== "cron";
    cron.required = !cron.disabled;
  });
  return el("section", { class: "card" }, el("h2", { text: workText("new") }),
    el("form", { class: "settings-editor work-form", onsubmit: (event) => {
      event.preventDefault();
      const body = { runner, folder: folder.value.trim(), prompt: prompt.value, goal: goal.value };
      if (title.value.trim()) body.title = title.value.trim();
      if (mode.value === "cron") body.cron = cron.value.trim();
      else body.at = new Date(at.value).toISOString();
      void submit("add", body, event.submitter);
    } }, workField("title", title), workField("folder", folder), workField("prompt", prompt),
    workField("goal", goal), workField("mode", mode), once, repeat,
    el("button", { class: "btn", type: "submit", id: "schedule-add", text: workText("add") })));
}

function scheduleRows(entries, submit, runner) {
  if (!entries.length) return [el("p", { class: "card", text: workText("emptySchedule") })];
  return entries.map((row) => el("section", { class: "card", "data-schedule": row.id },
    el("h2", { text: row.title || row.id }),
    el("p", { text: row.next_at ? workText("next", {
      date: new Date(row.next_at).toLocaleString(state.ui.lang),
    }) : workText("queued") }),
    row.cron ? el("p", { text: workText("cronValue", { cron: row.cron }) }) : null,
    row.last_task ? el("p", { text: workText("task", { task: row.last_task }) }) : null,
    el("button", { class: "btn", type: "button", text: workText("remove"), onclick: (event) => {
      if (window.confirm(workText("confirmRemove"))) void submit("remove", { runner, id: row.id }, event.currentTarget);
    } })));
}

function decisionRows(entries, submit, runner) {
  if (!entries.length) return [el("p", { class: "card", text: workText("emptyDecisions") })];
  return entries.map((row) => {
    const option = optionList(row.options.map((label, index) => [String(index + 1), label]), "1");
    return el("section", { class: "card", "data-decision": row.id },
      el("h2", { text: row.question }),
      el("p", { class: "muted", text: `${row.id} · ${workText("task", { task: row.task })}` }),
      row.recommendation ? el("p", { text: workText("recommendation", { text: row.recommendation }) }) : null,
      el("form", { class: "settings-editor work-form", onsubmit: (event) => {
        event.preventDefault();
        if (window.confirm(workText("confirmDecision"))) {
          void submit("answer", { runner, task: row.task, id: row.id, revision: row.revision,
            option: Number(option.value), confirm: true }, event.submitter);
        }
      } }, workField("option", option),
      el("button", { class: "btn", type: "submit", text: workText("answer") })));
  });
}

function mcpSettings() {
  const client = optionList([["all", workText("both")], ["claude", "Claude Code"], ["codex", "Codex"]], "all",
    { id: "mcp-target" });
  const note = el("p", { role: "status", id: "mcp-install-status", class: "muted" });
  return el("section", { class: "card" }, el("h2", { text: workText("mcp") }),
    el("form", { class: "settings-editor work-form", onsubmit: async (event) => {
      event.preventDefault();
      const button = event.submitter;
      button.disabled = true;
      try {
        await api("/api/accounts/mcp", { method: "POST", body: { target: client.value } });
        note.textContent = workText("mcpReady");
      } catch {
        note.textContent = workText("mcpFailed");
      } finally {
        button.disabled = false;
      }
    } }, workField("client", client), el("button", { class: "btn", id: "mcp-install",
      type: "submit", text: workText("mcpInstall") })), note);
}
