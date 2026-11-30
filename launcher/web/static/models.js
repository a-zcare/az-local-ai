"use strict";

const mw = (key, vars) => t(`models.${key}`, vars);

function modelBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return mw("unknown");
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  const index = Math.max(0, Math.min(units.length - 1, Math.floor(Math.log2(bytes) / 10)));
  return `${(bytes / 1024 ** index).toLocaleString(state.ui.lang, { maximumFractionDigits: 1 })} ${units[index]}`;
}

function modelStatusChip(job) {
  if (!state.ui.sections.models || !job || !["running", "failed", "interrupted"].includes(job.state)) return null;
  const text = mw(job.state === "running" ? "running" : "failed");
  return chip(job.state === "running" ? "run" : "warn", text, `${text} · ${job.name}`);
}

function modelPost(action, body) {
  return api(`/api/models/${action}`, { method: "POST", body });
}

function modelsView() {
  let request = null, estimate = null, busy = false, storeReady = false, active = false;
  const list = el("div", { id: "models-list", "aria-busy": "true" });
  const resources = el("p", { class: "help" });
  const jobBox = el("div", { class: "models-job", hidden: true });
  const jobText = el("p", { role: "status" });
  const progress = el("progress", { max: 100, "aria-label": mw("progress"), hidden: true });
  jobBox.append(jobText, progress);
  const feedback = el("p", { class: "help", role: "status" });
  const source = el("select", { id: "models-source", onchange: changeSource },
    ["ollama", "hf", "gguf"].map((id) => el("option", { value: id, text: mw(id) })));
  const value = el("input", { id: "models-value", required: true, oninput: invalidate });
  const name = el("input", { id: "models-name", oninput: invalidate });
  const nameField = el("label", { class: "models-field", hidden: true }, mw("name"), name);
  const valueLabel = el("span");
  const browse = el("button", { type: "button", class: "btn", text: mw("browse"), hidden: true, onclick: pick });
  const inspect = el("button", { type: "submit", class: "btn", text: mw("check"), disabled: true });
  const start = el("button", { type: "button", class: "btn primary", text: mw("add"), disabled: true, onclick: install });
  const form = el("form", { class: "models-form", onsubmit: preview },
    el("label", { class: "models-field" }, mw("source"), source),
    el("div", { class: "models-input" },
      el("label", { class: "models-field" }, valueLabel, value), browse),
    nameField, el("div", { class: "parity-actions" }, inspect, start), feedback);
  const refresh = el("button", { type: "button", class: "btn", text: mw("refresh"), onclick: load });
  const view = el("div", { class: "models-grid" },
    el("section", { class: "card" }, el("h2", { text: mw("installed") }), resources, refresh, list),
    el("section", { class: "card" }, el("h2", { text: mw("install") }), form, jobBox));

  function controls() {
    source.disabled = value.disabled = name.disabled = browse.disabled = busy;
    inspect.disabled = busy || active || !storeReady;
    start.disabled = inspect.disabled || !estimate?.fits || (request?.source === "gguf" && estimate?.exists);
    for (const button of list.querySelectorAll("button")) button.disabled = busy || active;
  }

  function invalidate() {
    estimate = request = null;
    feedback.textContent = "";
    controls();
  }

  function changeSource() {
    value.value = "";
    nameField.hidden = source.value !== "gguf";
    name.required = !nameField.hidden;
    valueLabel.textContent = mw(`input.${source.value}`);
    value.placeholder = { ollama: "qwen3.5:9b", hf: "https://huggingface.co/user/repo:Q4_K_M",
      gguf: "/path/to/model.gguf" }[source.value];
    browse.hidden = nameField.hidden || !window.pywebview?.api?.choose_gguf;
    invalidate();
    if (source.value === "gguf" && browse.hidden) feedback.textContent = mw("pathHint");
  }

  async function pick() {
    try {
      const path = await window.pywebview.api.choose_gguf();
      if (path) {
        value.value = path;
        if (!name.value) name.value = path.split(/[\\/]/).at(-1).replace(/\.gguf$/i, "")
          .toLowerCase().replace(/[^a-z0-9_.-]+/g, "-").replace(/^[^a-z0-9_]+/, "").slice(0, 128);
        invalidate();
      }
    } catch {
      feedback.textContent = mw("pickerError");
    }
  }

  async function perform(operation) {
    if (busy) return;
    busy = true;
    controls();
    try {
      await operation();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      busy = false;
      controls();
    }
  }

  function preview(event) {
    event.preventDefault();
    invalidate();
    void perform(async () => {
      request = { source: source.value, value: value.value.trim(), name: name.value.trim() };
      estimate = await modelPost("preview", request);
      const summary = mw("estimate", { name: estimate.name, size: modelBytes(estimate.size),
        free: modelBytes(estimate.disk_free) });
      const warning = !estimate.fits ? mw("noSpace") :
        estimate.exists ? mw(request.source === "gguf" ? "nameTaken" : "update") : "";
      feedback.textContent = [summary, warning].filter(Boolean).join(" ");
    });
  }

  function install() {
    if (!estimate?.fits || !request) return;
    void perform(async () => {
      const input = { ...request, size: estimate.size, name_checked: estimate.name };
      invalidate();
      renderJob(await modelPost("start", input));
      void refreshStatus();
    });
  }

  function modelAction(action, model) {
    if (action === "remove" && !window.confirm(mw("confirm", { name: model.name }))) return;
    void perform(async () => {
      const data = { name: model.name };
      if (action === "remove") data.confirm = true;
      await modelPost(action, data);
      invalidate();
      await load();
      void refreshStatus();
    });
  }

  function renderInventory(data) {
    storeReady = data.available;
    const vram = data.gpus.length ? data.gpus.map((gpu, i) =>
      mw("gpu", { index: i + 1, free: modelBytes(gpu.free), total: modelBytes(gpu.total) })).join(" · ") : mw("noVram");
    resources.textContent = `${mw("disk", { free: modelBytes(data.disk_free) })} · ${vram}`;
    if (!storeReady || !data.models.length) {
      list.replaceChildren(el("p", { class: "empty", text: mw(storeReady ? "empty" : "offline") }));
      return;
    }
    const selected = data.models.some((model) => model.qwen);
    const rows = data.models.map((model) => {
      const date = new Date(model.modified_at ?? "");
      const updated = Number.isNaN(date.getTime()) ? mw("unknown") : date.toLocaleString(state.ui.lang);
      const usage = [model.qwen && mw("qwen"), model.litellm && "LiteLLM",
        model.open_webui && mw(model.open_webui === "configured" ? "webuiConfigured" : "webui")].filter(Boolean);
      return el("li", {},
        el("strong", { text: model.name }),
        el("p", { class: "help", text: [modelBytes(model.size), updated, ...usage].join(" · ") }),
        el("div", { class: "parity-actions" },
          !model.qwen ? el("button", { class: "btn", type: "button", text: mw("setDefault"),
            "aria-label": mw("setDefaultFor", model), onclick: () => modelAction("default", model) }) : null,
          el("button", { class: "btn danger", type: "button", text: mw("remove"),
            "aria-label": mw("removeFor", model), onclick: () => modelAction("remove", model) })));
    });
    list.replaceChildren(!selected && data.qwen ? el("p", { class: "help", text: mw("qwenMissing", { name: data.qwen }) }) : "",
      el("ul", { class: "agent-registry-list" }, rows));
  }

  function renderJob(job) {
    active = job?.state === "running";
    jobBox.hidden = !job;
    progress.hidden = !active;
    if (!job) {
      controls();
      return;
    }
    const status = active ? mw(`stage.${job.stage}`) : mw(job.state);
    const text = `${job.name} · ${status}`;
    if (jobText.textContent !== text) jobText.textContent = text;
    if (active && Number.isInteger(job.percent)) progress.value = job.percent;
    else progress.removeAttribute("value");
    controls();
  }

  async function load() {
    list.setAttribute("aria-busy", "true");
    try {
      const data = await api("/api/models/list");
      renderInventory(data);
      renderJob(data.job);
    } catch (error) {
      storeReady = false;
      list.replaceChildren(el("p", { class: "empty", text: error.message }));
    } finally {
      list.setAttribute("aria-busy", "false");
      controls();
    }
  }

  async function poll() {
    if (!view.isConnected) return;
    browse.hidden = source.value !== "gguf" || !window.pywebview?.api?.choose_gguf;
    try {
      const { job } = await api("/api/models/job");
      if (active && job?.state !== "running") await load();
      else renderJob(job);
    } catch {
      // Keep the last known state. A refresh is available if the connection stays down.
    }
    setTimeout(poll, active ? 900 : 3000);
  }

  changeSource();
  void load().then(() => { setTimeout(poll, 900); });
  return [view];
}
