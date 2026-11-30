"use strict";

const bk = (key, vars) => t(`backups.${key}`, vars);
const backupApi = (action, body) => api(`/api/backups/${action}`,
  body === undefined ? {} : { method: "POST", body });

function backupResult(result) {
  if (!result) return "";
  if (result.error) {
    const message = bk(`error.${result.error}`);
    return message.startsWith("backups.error.") ? bk("error.command") : message;
  }
  return bk(result.warning === "retention" ? "retentionWarning" : result.status,
    { path: result.destination, count: result.removed?.length ?? 0 });
}

let lastBackupNotification;

async function pollBackupStatus() {
  if (!state.ui.sections.backups) return;
  try {
    const { last } = await backupApi("status");
    const previous = lastBackupNotification;
    const marker = last ? `${last.at}:${last.status}` : null;
    lastBackupNotification = marker;
    if (!last || marker === previous) return;
    const notice = $("backup-last");
    if (notice) notice.textContent = `${timeText(last.at)} · ${backupResult(last)}`;
    if (last.scheduled && last.status !== "running") {
      toast(backupResult(last));
      document.dispatchEvent(new Event("az-backup-finished"));
    }
  } catch {
    // A later poll can read the persisted result after the launcher reconnects.
  }
}

function backupsView() {
  const label = (name, input) => el("label", { class: "parity-field" }, el("span", { text: bk(name) }), input);
  const checkbox = (id) => el("input", { type: "checkbox", id: `backup-${id}` });
  const checkLabel = (name, input) => el("label", { class: "backup-check" }, input, el("span", { text: bk(name) }));
  const button = (name, handler, attrs = {}) => el("button", { type: "button", class: "btn", text: bk(name), onclick: handler, ...attrs });
  const select = (id, items) => el("select", { id: `backup-${id}` }, items.map(([value, name]) =>
    el("option", { value, text: bk(name) })));
  const enabled = checkbox("enabled");
  const secrets = checkbox("secrets");
  const sources = ["github", "settings", "queue", "folders"].map((id) => [id, checkbox(id)]);
  const destination = el("input", { type: "text", id: "backup-destination", required: true });
  const folders = el("textarea", { id: "backup-folders-list", rows: 3 });
  const time = el("input", { type: "time", id: "backup-time", required: true });
  const keep = el("input", { type: "number", id: "backup-keep", min: 1, max: 365, required: true });
  const schedule = select("schedule", ["manual", "daily", "weekly"].map((name) => [name, name]));
  const weekday = select("weekday", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((name, index) => [index, name]));
  const status = el("p", { id: "backup-feedback", class: "help", role: "status", text: bk("loading") });
  const last = el("p", { id: "backup-last", class: "help" });
  const rows = el("div", { id: "backup-list", class: "parity-fields" });
  const run = button("run", () => perform("run", {}), { id: "backup-run", disabled: true });
  const prune = button("prune", () => {
    if (confirm(bk("confirmPrune"))) perform("prune", { confirmed: true });
  }, { id: "backup-prune", disabled: true });
  const timeField = label("time", time);
  const weekdayField = label("weekday", weekday);
  const foldersField = label("folderList", folders);
  const destinationField = label("destination", destination);
  const save = el("button", { text: bk("save"), class: "btn primary", type: "submit", id: "backup-save", disabled: true });
  let saved;

  function sync() {
    timeField.hidden = schedule.value === "manual";
    weekdayField.hidden = schedule.value !== "weekly";
    foldersField.hidden = !sources.find(([name]) => name === "folders")[1].checked;
  }

  function fill(data) {
    saved = data;
    enabled.checked = data.enabled;
    secrets.checked = data.secrets;
    for (const [name, input] of sources) input.checked = data.sources.includes(name);
    destination.value = data.destination;
    folders.value = data.folders.join("\n");
    schedule.value = data.schedule;
    time.value = data.time;
    weekday.value = data.weekday;
    keep.value = data.keep;
    sync();
  }

  function renderCopy(copy) {
    const units = ["byte", "kilobyte", "megabyte", "gigabyte", "terabyte"];
    const order = copy.size > 0 ? Math.min(units.length - 1, Math.floor(Math.log10(copy.size) / 3)) : 0;
    const size = new Intl.NumberFormat(state.ui.lang, { style: "unit", unit: units[order], maximumFractionDigits: 2 })
      .format(copy.size / 1000 ** order);
    const path = el("input", { type: "text", required: true });
    const restore = el("form", { class: "parity-actions", onsubmit(event) {
      event.preventDefault();
      perform("restore", { id: copy.id, destination: path.value.trim() });
    }}, label("restorePath", path), el("button", { class: "btn", type: "submit", text: bk("restore") }));
    return el("article", { class: "setup-row backup-copy", "data-id": copy.id },
      el("h3", { text: copy.id }),
      el("p", { class: "help", text: copy.secrets ? `${size} · ${bk("hasSecrets")}` : size }),
      button("verify", () => perform("verify", { id: copy.id })), restore);
  }

  async function load(reset) {
    const data = await backupApi("list");
    if (!rows.isConnected) return;
    if (reset) fill(data.settings);
    run.disabled = !data.settings.enabled;
    prune.disabled = data.snapshots.length <= data.settings.keep;
    save.disabled = false;
    last.textContent = data.last ? `${timeText(data.last.at)} · ${backupResult(data.last)}` : "";
    rows.replaceChildren(...(data.snapshots.length ? data.snapshots.map(renderCopy) :
      [el("p", { class: "help", text: bk("empty") })]));
  }

  async function perform(action, body) {
    if (form.inert) return;
    form.inert = rows.inert = true;
    run.disabled = prune.disabled = true;
    status.textContent = bk(action === "run" ? "running" : "loading");
    try {
      const result = await backupApi(action, body);
      if (action === "configure") fill(result.settings);
      const message = backupResult(result);
      status.textContent = message;
      if (action === "run") toast(message);
      if (["configure", "run", "prune"].includes(action)) await load(false);
    } catch (error) {
      status.textContent = backupResult({ error: error.message });
    } finally {
      form.inert = rows.inert = false;
      run.disabled = !saved?.enabled;
      prune.disabled = rows.querySelectorAll(".backup-copy").length <= (saved?.keep ?? 0);
    }
  }

  const form = el("form", { class: "parity-fields", onchange: sync, onsubmit(event) {
    event.preventDefault();
    const consent = secrets.checked && !saved?.secrets;
    if (consent && !confirm(bk("secretWarning"))) return;
    perform("configure", {
      enabled: enabled.checked, secrets: secrets.checked, confirm_secrets: consent,
      sources: sources.filter(([, input]) => input.checked).map(([id]) => id),
      folders: folders.value.split("\n").map((line) => line.trim()).filter(Boolean),
      destination: destination.value.trim(), schedule: schedule.value, time: time.value,
      weekday: Number(weekday.value), keep: Number(keep.value),
    });
  }},
  checkLabel("enabled", enabled),
  el("fieldset", { class: "backup-sources" }, el("legend", { text: bk("sources") }),
    sources.map(([name, input]) => checkLabel(name, input))),
  foldersField,
  el("div", { class: "parity-actions" }, destinationField, button("browse", async () => {
    try {
      const result = await api("/api/parity/desktop", { method: "POST", body: { action: "select-folder" } });
      if (result.folder) destination.value = result.folder;
    } catch {
      status.textContent = bk("error.path");
    }
  })),
  el("div", { class: "parity-actions" }, label("schedule", schedule), weekdayField, timeField, label("keep", keep)),
  el("p", { class: "help", text: bk("scheduleHelp") }),
  checkLabel("includeSecrets", secrets),
  el("p", { class: "help", text: bk("secretWarning") }),
  save);

  const reload = () => load(false).catch((error) => { status.textContent = backupResult({ error: error.message }); });
  const oldListener = backupsView.listener;
  if (oldListener) document.removeEventListener("az-backup-finished", oldListener);
  backupsView.listener = () => { if (rows.isConnected && !form.inert) reload(); };
  document.addEventListener("az-backup-finished", backupsView.listener);
  load(true).then(() => { status.textContent = ""; })
    .catch((error) => { status.textContent = backupResult({ error: error.message }); });
  return [
    el("section", { class: "card parity-card" }, el("h2", { text: bk("configuration") }), form),
    el("section", { class: "card parity-card" }, el("h2", { text: bk("copies") }),
      el("div", { class: "parity-actions" }, run, prune), status, last, rows),
  ];
}
