"use strict";

const updateText = (key, vars) => t(`updates.${key}`, vars);

function updatesView() {
  const installed = el("p", { id: "updates-installed" });
  const latest = el("p", { id: "updates-latest", hidden: true });
  const notes = el("pre", { id: "updates-notes", class: "setup-commands", tabindex: "0", hidden: true });
  const feedback = el("p", { id: "updates-feedback", role: "status", class: "help" });
  const check = el("button", { type: "button", class: "btn primary", text: updateText("check"), disabled: true, onclick: checkRelease });
  const apply = el("button", { type: "button", class: "btn primary", text: updateText("apply"), hidden: true, onclick: () => change("apply") });
  const versions = el("select", { id: "updates-versions", disabled: true, onchange: syncControls });
  const rollback = el("button", { type: "button", class: "btn", text: updateText("rollback"), disabled: true, onclick: () => change("rollback") });
  let available = "";
  let ready = false;
  let busy = true;
  let switched = false;

  function syncControls() {
    check.disabled = !ready || busy || switched;
    apply.disabled = busy || switched;
    apply.hidden = !available;
    versions.disabled = busy || switched || versions.options.length < 2;
    rollback.disabled = versions.disabled || !versions.value;
  }

  function failure(error) {
    const reasons = ["busy", "download", "release", "checksum", "archive", "version", "health",
      "runtime", "not-newer", "already-active", "filesystem"];
    return updateText(reasons.includes(error.message) ? `error.${error.message}` : "error.generic");
  }

  async function loadInstalled() {
    try {
      const result = await api("/api/updates/list");
      ready = result.status === "ready";
      installed.textContent = ready ? updateText("installed", { version: result.installed }) : updateText("unmanaged");
      versions.replaceChildren(el("option", { value: "", text: updateText("choose") }),
        ...result.versions.filter(item => !item.active).map(item =>
          el("option", { value: item.id, text: `${item.version} · ${item.id}` })));
    } catch (error) {
      feedback.textContent = failure(error);
    } finally {
      busy = false;
      syncControls();
    }
  }

  async function checkRelease() {
    busy = true;
    available = "";
    latest.hidden = notes.hidden = true;
    feedback.textContent = updateText("checking");
    syncControls();
    try {
      const result = await api("/api/updates/check", { method: "POST", body: {} });
      latest.hidden = notes.hidden = !result.latest;
      latest.textContent = updateText("latest", { version: result.latest });
      notes.textContent = result.notes || updateText("emptyNotes");
      feedback.textContent = updateText(result.status);
      if (result.status === "available") available = result.latest;
    } catch (error) {
      feedback.textContent = failure(error);
    } finally {
      busy = false;
      syncControls();
    }
  }

  async function change(action) {
    busy = true;
    syncControls();
    feedback.textContent = updateText(action === "apply" ? "applying" : "rollingBack");
    try {
      const body = action === "apply" ? { tag: available } : { runtime: versions.value };
      const result = await api(`/api/updates/${action}`, { method: "POST", body });
      switched = true;
      installed.textContent = updateText("installed", { version: result.installed });
      feedback.textContent = updateText("restart", { version: result.installed });
    } catch (error) {
      feedback.textContent = failure(error);
    } finally {
      busy = false;
      syncControls();
    }
  }

  queueMicrotask(loadInstalled);
  return [
    el("section", { class: "card" }, installed, el("div", { class: "parity-actions" }, check, apply), latest, notes),
    el("section", { class: "card" }, el("h2", { text: updateText("versions") }),
      el("label", { for: versions.id, text: updateText("target") }),
      el("div", { class: "parity-actions" }, versions, rollback)),
    feedback,
  ];
}
