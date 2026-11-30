"use strict";

const pf = (key, vars) => t(`profiles.${key}`, vars);
let profileBusy = false;
let profileEditing = null;

function activeProfile() {
  return state.profiles?.profiles.find(({ id }) => id === state.profiles.active);
}

function profileName(profile) {
  return profile.built_in ? pf(`preset.${profile.id}`) : profile.name;
}

function profilePicker() {
  const profile = activeProfile();
  renderChips("profile-chips", [profile ? chip("ok", profileName(profile)) : chip("muted", t("status.profileOff"))]);
  const picker = $("profile-picker");
  picker.hidden = !profile;
  picker.disabled = profileBusy;
  if (!profile) return;
  const data = state.profiles;
  const rendered = `${data.revision}:${state.ui.lang}`;
  if (picker.dataset.rendered !== rendered) {
    picker.replaceChildren(...data.profiles.map((entry) =>
      el("option", { value: entry.id, text: profileName(entry) })));
    picker.dataset.rendered = rendered;
  }
  picker.value = profile.id;
  picker.setAttribute("aria-label", pf("switch"));
}

async function changeProfile(action, body) {
  if (profileBusy) return;
  const focus = document.activeElement?.id;
  profileBusy = true;
  $("profile-picker").disabled = true;
  $("profiles-controls")?.setAttribute("disabled", "");
  try {
    state.profiles = await api(`/api/profiles/${action}`, { method: "POST", body });
    profileEditing = null;
    const outcomes = Object.values(state.profiles.launch || {}).flatMap(Object.entries);
    const incomplete = outcomes.filter(([, status]) => status !== "started");
    toast(incomplete.length ? pf("incomplete", {
      items: incomplete.map(([name, status]) => `${name} (${pf(status)})`).join(", "),
    }) : pf("saved"));
    onRoute();
  } catch (error) {
    toast(pf("failure", { reason: pf(`error.${Object.hasOwn(profileErrors, error.message) ? error.message : "storage"}`) }));
  } finally {
    profileBusy = false;
    $("profiles-controls")?.removeAttribute("disabled");
    profilePicker();
    if (focus) $(focus)?.focus({ preventScroll: true });
  }
}

const profileErrors = {
  invalid: true, name: true, local_required: true, ollama_required: true, storage: true,
  busy: true, unknown: true, disabled: true, limit: true, built_in: true, stale: true,
};

function profileField(key, control) {
  return el("label", { class: "parity-field" }, el("span", { text: pf(key) }), control);
}

function profileOptions(key, items, chosen, label = (id) => id) {
  return el("fieldset", { class: "settings-choices" }, el("legend", { text: pf(key) }),
    items.map((id) => el("label", { class: "toggle-option" },
      el("input", { type: "checkbox", name: key, value: id, checked: chosen.includes(id) }), label(id))));
}

function profileEditor(data) {
  const { action, source } = profileEditing;
  const name = el("input", { id: "profile-name", name: "name", type: "text", maxlength: 60, required: true,
    value: action === "copy" ? pf("copyName", { name: profileName(source) }).slice(0, 60) : source.name });
  const fields = action === "copy" ? [] : [
    el("label", { class: "toggle-option" }, el("input", { type: "checkbox", name: "local-ai", checked: source.local_ai }), pf("localAI")),
    profileField("order", el("input", { name: "order", type: "text", value: source.order.join(", "),
      placeholder: "claude, codex", "aria-describedby": "profile-order-help" })),
    el("p", { class: "muted", id: "profile-order-help", text: pf("orderHelp") }),
    profileField("models", el("input", { name: "models", type: "text", value: source.models.join(", "), placeholder: "qwen3.5:9b" })),
    profileOptions("services", data.services, source.services),
    profileOptions("sections", data.sections.filter((id) => !data.required_sections.includes(id)),
      source.sections, (id) => t(`nav.${id}`)),
  ];
  return el("form", { class: "settings-editor profile-editor", onsubmit: (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (action === "copy") {
      void changeProfile(action, { id: source.id, name: name.value });
      return;
    }
    const items = (key) => form.get(key).split(",").map((item) => item.trim()).filter(Boolean);
    const profile = { name: name.value, local_ai: form.has("local-ai"), order: items("order"),
      models: items("models"), services: form.getAll("services"), sections: form.getAll("sections") };
    const body = action === "edit" ? { id: source.id, profile, revision: profileEditing.revision } : { profile };
    void changeProfile(action, body);
  } }, profileField("name", name), fields,
  actions(el("button", { class: "btn primary", type: "submit", text: pf("save") }),
    el("button", { class: "btn", type: "button", text: pf("cancel"), onclick: () => {
      profileEditing = null;
      renderSection();
      $("profile-create")?.focus();
    } })));
}

function profilesView() {
  const data = state.profiles;
  if (!data) return el("p", { role: "status", text: pf("error.storage") });
  const edit = (action, source) => {
    profileEditing = { action, source, revision: data.revision };
    renderSection();
    $("profile-name").focus();
  };
  const button = (label, id, onclick) => el("button", { class: "btn", type: "button", id, text: pf(label), onclick });
  const toggle = el("input", { id: "profiles-enabled", type: "checkbox", checked: data.enabled, onchange: (event) => {
    const enabled = event.target.checked;
    event.target.checked = data.enabled;
    void changeProfile("enable", { enabled });
  } });
  return el("section", { class: "card" },
    el("fieldset", { class: "profile-controls", id: "profiles-controls", disabled: profileBusy },
      el("legend", { text: pf("settings") }),
      el("label", { class: "toggle-option" }, toggle, pf("enable")),
      data.enabled ? [
        el("p", { class: "muted", text: pf("running") }),
        actions(button("create", "profile-create", () => edit("create", {
          name: "", local_ai: false, services: [], sections: [...data.required_sections, "runner"], order: [], models: [],
        }))),
        profileEditing ? profileEditor(data) : null,
        el("ul", { class: "profile-list" }, data.profiles.map((profile) =>
          el("li", { class: "card", "data-profile": profile.id },
            el("h2", { text: profileName(profile) }),
            el("p", { class: "muted", text: pf("details", {
              order: profile.order.join(" → ") || pf("defaultOrder"),
              local: pf(profile.local_ai ? "on" : "off"),
              services: profile.services.join(", ") || pf("none"),
              models: profile.models.join(", ") || pf("none"),
            }) }),
            el("p", { text: profile.sections.map((id) => t(`nav.${id}`)).join(", ") }),
            actions(button(profile.id === data.active ? "reapply" : "apply", `activate-${profile.id}`,
              () => void changeProfile("switch", { id: profile.id })),
            button("copy", `copy-${profile.id}`, () => edit("copy", profile)),
            profile.built_in ? null : button("edit", `edit-${profile.id}`, () => edit("edit", profile)),
            profile.built_in ? null : button("delete", `delete-${profile.id}`, () => {
              if (window.confirm(pf("confirmDelete", { name: profileName(profile) }))) {
                void changeProfile("delete", { id: profile.id, revision: data.revision });
              }
            }))))),
      ] : null));
}

async function refreshProfiles(previousRevision) {
  if (profileBusy || state.profiles?.revision === previousRevision || previousRevision === undefined) return;
  const profiles = await api("/api/profiles");
  if (profileBusy) return;
  state.profiles = profiles;
  const section = currentFromLocation();
  if (state.section !== section) onRoute();
  else {
    renderNav();
    if (section === "profiles" && !profileEditing) renderSection();
  }
}
