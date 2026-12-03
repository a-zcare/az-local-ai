"use strict";

const libraryFields = {
  roles: { name: 120, description: 2000, rules: 8000, skills: 0, format: 0 },
  templates: { name: 120, description: 2000, prompt: 8000, role: 0, format: 0, agent: 0 },
  formats: { name: 120, instructions: 8000 },
};

function libraryValue(item, key) {
  return (state.ui.lang === "ru" ? item.ru?.[key] : undefined) ?? item[key];
}

function libraryLabel(item) {
  const name = libraryValue(item, "name");
  return item.builtin ? `${name} · ${t("settings.builtin")}` : name;
}

function settingField(key, control) {
  const label = t(`settings.field.${key}`);
  control.setAttribute("aria-label", label);
  return el("label", { class: "parity-field" }, el("span", { text: label }), control);
}

function settingChoices(key, entries) {
  return el("fieldset", { class: "settings-choices" }, el("legend", { text: t(`settings.${key}`) }),
    entries.map(([id, label]) => {
      const input = el("input", { id: `setting-${key}-${id}`, type: "checkbox", checked: state.ui[key][id],
        onchange: (event) => saveUi({ [key]: { [id]: event.target.checked } }) });
      const description = key === "sections" ? t(`layout.section.${id}`) : t(`layout.feature.${id}`);
      return el("div", { class: "toggle-option" }, checkWithHelp(input, label, description));
    }));
}

function interfaceSettings() {
  const ui = state.ui;
  const select = (id, value, entries, key) => optionList(entries, value, {
    id, onchange: (event) => saveUi({ [key]: event.target.value }),
  });
  const scale = el("input", { type: "range", id: "set-scale", min: "0.8", max: "1.6", step: "0.1", value: ui.scale,
    oninput: (event) => { $("set-scale-value").textContent = `${Math.round(event.target.value * 100)}%`; },
    onchange: (event) => saveUi({ scale: Number(event.target.value) }) });
  return el("section", { class: "card" }, el("h2", { text: t("settings.interface") }),
    el("div", { class: "form-row" }, el("label", { for: "set-lang", text: t("settings.language") }),
      select("set-lang", ui.lang, [["en", "English"], ["ru", "Русский"]], "lang")),
    el("div", { class: "form-row" }, el("label", { for: "set-theme", text: t("settings.theme") }),
      select("set-theme", ui.theme, ["dark", "light", "system"].map((key) => [key, t(`settings.theme.${key}`)]), "theme")),
    el("div", { class: "form-row" }, el("label", { for: "set-scale", text: t("settings.scale") }), scale,
      el("output", { id: "set-scale-value", for: "set-scale", text: `${Math.round(ui.scale * 100)}%` })));
}

function visibilitySettings() {
  return el("section", { class: "card settings-visibility" },
    el("h2", { text: t("layout.visibility") }),
    el("div", { class: "parity-grid" },
      settingChoices("sections", SECTIONS.filter(({ id }) => !["home", "settings", "profiles"].includes(id))
        .map(({ id }) => [id, t(`nav.${id}`)])),
      settingChoices("features", Object.keys(state.ui.features).map((id) => [id, t(`settings.feature.${id}`)]))));
}

function defaultSettings() {
  const folder = el("input", { type: "text", id: "default-folder", value: state.ui.defaults.folder,
    placeholder: state.parity.project });
  const permissions = optionList(["safe", "full"].map((key) => [key, t(`settings.${key}`)]),
    state.ui.defaults.permissions, { id: "default-permissions" });
  const order = el("input", { type: "text", id: "default-order", value: state.parity.settings.AGENT_ORDER });
  return el("section", { class: "card" }, el("h2", { text: t("settings.defaults") }),
    el("form", { class: "settings-editor", onsubmit: async (event) => {
      event.preventDefault();
      if (permissions.value === "full" && state.ui.defaults.permissions !== "full" && !window.confirm(p("fullConfirm"))) return;
      const button = event.submitter;
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      try {
        if (order.value.trim() !== state.parity.settings.AGENT_ORDER) {
          await api("/api/parity/agent", { method: "POST", body: { action: "setting", key: "AGENT_ORDER", value: order.value } });
          state.parity = await api("/api/parity");
        }
        await saveUi({ defaults: { folder: folder.value.trim(), permissions: permissions.value } });
      } catch (error) {
        toast(t("actions.failed", { error: error.message }));
      } finally {
        button.disabled = false;
        button.removeAttribute("aria-busy");
      }
    } }, settingField("folder", folder), settingField("permissions", permissions),
    settingField("order", order), el("button", { type: "submit", class: "btn", text: p("save") })));
}

function libraryInput(key, limit, value) {
  if (key === "skills") {
    const skills = [...new Set([...state.librarySkills, ...(value || [])])].sort();
    return el("fieldset", { class: "settings-choices", "data-field": key },
      el("legend", { text: t("settings.field.skills") }),
      skills.length ? skills.map((name) => el("label", { class: "parity-check" },
        el("input", { type: "checkbox", value: name, checked: value?.includes(name) }), name))
        : el("p", { class: "muted", text: t("settings.noSkills") }));
  }
  if (key === "agent") {
    const choices = state.libraryAgents.map(({ id }) => [id, id]);
    if (value && !choices.some(([id]) => id === value)) choices.push([value, value]);
    return settingField(key, optionList([["", t("settings.automatic")], ...choices], value || "", { "data-field": key }));
  }
  if (["role", "format"].includes(key)) {
    const entries = [["", t("settings.none")], ...state.library[`${key}s`].map((item) => [item.id, libraryLabel(item)])];
    return settingField(key, optionList(entries, value || "", { "data-field": key }));
  }
  const attrs = { "data-field": key, maxlength: limit, required: key === "name" };
  return settingField(key, limit <= 120 ? el("input", { ...attrs, type: "text", value: value || "" })
    : el("textarea", { ...attrs, rows: 3 }, value || ""));
}

function libraryCollection(collection) {
  const items = state.library[collection];
  const select = optionList([["", t("settings.new")], ...items.map((item) => [item.id, libraryLabel(item)])], "",
    { "aria-label": t(`settings.${collection}`) });
  const form = el("form", { class: "settings-editor" });
  function renderEditor() {
    const item = items.find(({ id }) => id === select.value);
    form.replaceChildren(...Object.entries(libraryFields[collection]).map(([key, limit]) =>
      libraryInput(key, limit, item ? libraryValue(item, key) ?? (key === "agent" ? item.runner?.agents?.[0] : undefined) : undefined)),
    actions(el("button", { type: "submit", class: "btn", text: p("save") }),
      item && !item.builtin ? el("button", { type: "button", class: "btn danger", text: t("settings.remove"),
        onclick: () => { if (window.confirm(t("settings.removeConfirm"))) edit(item.id, null); } }) : null));
  }
  async function edit(id, values) {
    if (form.getAttribute("aria-busy") === "true") return;
    form.setAttribute("aria-busy", "true");
    try {
      state.library = await api("/api/settings/roles", {
        method: "PUT", body: { id, collection, values, revision: state.library.revision, lang: state.ui.lang },
      });
      renderSettingsLibrary(collection, values ? id : "");
      toast(t("settings.saved"));
    } catch (error) {
      toast(t("actions.failed", { error: error.message }));
    } finally {
      form.removeAttribute("aria-busy");
    }
  }
  select.addEventListener("change", renderEditor);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = Object.fromEntries([...form.querySelectorAll("[data-field]")].map((control) =>
      [control.dataset.field, control.dataset.field === "skills" ?
        [...control.querySelectorAll("input:checked")].map((input) => input.value) : control.value]));
    edit(select.value || crypto.randomUUID(), values);
  });
  renderEditor();
  return el("details", { "data-collection": collection },
    el("summary", { text: t(`settings.${collection}`) }), select, form);
}

function renderSettingsLibrary(active, item) {
  const host = $("settings-library");
  if (!host || !state.library) return;
  const opened = new Set([...host.querySelectorAll("details[open]")].map((node) => node.dataset.collection));
  if (active) opened.add(active);
  host.replaceChildren(actions(el("button", { type: "button", class: "btn", text: t("settings.resetLibrary"),
    onclick: async (event) => {
      if (!window.confirm(t("settings.resetLibraryConfirm"))) return;
      const button = event.currentTarget;
      button.disabled = true;
      try {
        state.library = await api("/api/settings/roles", { method: "PUT", body: { reset: true, revision: state.library.revision } });
        renderSettingsLibrary();
        toast(t("settings.saved"));
      } catch (error) {
        toast(t("actions.failed", { error: error.message }));
      } finally {
        button.disabled = false;
      }
    } })), ...Object.keys(libraryFields).map(libraryCollection));
  host.querySelectorAll("details").forEach((node) => {
    node.open = opened.has(node.dataset.collection);
    if (node.dataset.collection === active) {
      const select = node.querySelector("select");
      select.value = item;
      select.dispatchEvent(new Event("change"));
      select.focus();
    }
  });
}

async function loadSettingsLibrary() {
  try {
    const [library, catalog, registry] = await Promise.all([api("/api/settings/roles"),
      api("/api/settings/skills").catch(() => ({ skills: [] })),
      api("/api/agents/status").catch(() => ({ agents: [] }))]);
    state.library = library;
    state.librarySkills = catalog.skills;
    state.libraryAgents = registry.agents.filter(({ enabled, state }) => enabled && state === "ready");
    renderSettingsLibrary();
  } catch (error) {
    if ($("settings-library")) $("settings-library").textContent = t("actions.failed", { error: error.message });
  }
}

function localSafetySetting() {
  const toggle = el("input", { type: "checkbox", disabled: true, id: "local-safety",
    onchange: async () => {
      toggle.disabled = true;
      try {
        const result = await api("/api/settings/local-safety", { method: "PUT", body: { safe_local: toggle.checked } });
        toggle.checked = result.safe_local;
      } catch (error) {
        toggle.checked = !toggle.checked;
        toast(t("actions.failed", { error: error.message }));
      } finally {
        toggle.disabled = false;
      }
    } });
  api("/api/settings/local-safety").then(({ safe_local }) => {
    toggle.checked = safe_local;
    toggle.disabled = false;
  }).catch((error) => toast(t("actions.failed", { error: error.message })));
  return el("section", { class: "card" }, el("h2", { text: t("registry.localModels") }),
    checkWithHelp(toggle, t("registry.safeLocal"), t("registry.safeHelp")));
}

function settingsView() {
  const library = el("div", { id: "settings-library" });
  library.textContent = t("settings.loading");
  return [el("div", { class: "settings-grid" }, interfaceSettings(), defaultSettings(), visibilitySettings(), localSafetySetting(),
    el("section", { class: "card settings-library-card" }, el("h2", { text: t("settings.library") }), library))];
}
