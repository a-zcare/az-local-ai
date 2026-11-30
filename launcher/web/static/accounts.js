"use strict";

const accountNames = { claude: "Claude Code", codex: "Codex", github: "GitHub CLI", ollama: "Ollama" };

function aw(key, vars) {
  return t(`accounts.${key}`, vars);
}

function accountStatus(id) {
  return state.ui?.sections.accounts && state.accounts?.accounts?.find((row) => row.id === id);
}

function accountText(row) {
  return aw(row.state);
}

function accountsChips() {
  const chips = [];
  const github = accountStatus("github");
  if (github) chips.push(chip(github.state === "signed-in" ? "ok" : "warn", "GitHub CLI",
    `GitHub CLI · ${accountText(github)}`));
  if (state.ui?.sections.accounts && state.accounts?.providers?.some((row) => row.enabled && !row.mask)) {
    chips.push(chip("warn", aw("apiKeys"), aw("missingKeys")));
  }
  return chips;
}

async function refreshAccounts(force = false) {
  if (!state.ui?.sections.accounts) return;
  if (state.accountsRequest) {
    if (!force) return;
    await state.accountsRequest;
    return refreshAccounts(true);
  }
  if (!force && Date.now() - (state.accountsFetched || 0) < 30000) return;
  state.accountsRequest = api("/api/accounts/status").catch(() => ({ error: true }));
  const data = await state.accountsRequest;
  state.accountsRequest = null;
  state.accountsFetched = Date.now();
  if (JSON.stringify(data) !== JSON.stringify(state.accounts)) {
    state.accounts = data;
    renderStatus();
  }
  updateAccountsView();
}

function accountsView() {
  const rows = el("div", { id: "accounts-data" });
  queueMicrotask(() => {
    updateAccountsView();
    void refreshAccounts();
  });
  return [
    el("div", { class: "parity-actions" },
      el("button", { class: "btn", type: "button", text: aw("refresh"),
        onclick: () => refreshAccounts(true) }),
      ...["limits", "probe"].map((action) => actionButton(action, (event) =>
        perform("accounts", action, {}, event.currentTarget)))),
    el("p", { id: "accounts-note", role: "status", class: "muted" }),
    rows,
    mcpSettings(),
    reportBox(),
  ];
}

function updateAccountsView() {
  const view = $("accounts-data");
  if (!view || view.dataset.snapshot === JSON.stringify(state.accounts)) return;
  if (Array.from(view.querySelectorAll('input[type="password"]')).some((input) => input.value)) return;
  view.dataset.snapshot = JSON.stringify(state.accounts);
  const data = state.accounts;
  if (!data || data.error) {
    view.replaceChildren(el("p", { class: "card", text: t(data?.error ? "status.error" : "status.loading") }));
    return;
  }
  const accounts = data.accounts.map((row) => el("section", { class: "card parity-card" },
    el("h2", { text: accountNames[row.id] }),
    el("p", { text: accountText(row) }),
    row.state === "signed-in" && row.id === "github" ? el("p", {
      text: aw("scopes", { scopes: row.scopes?.join(", ") || aw("noScopes") }),
    }) : null,
    row.id === "ollama" && row.state === "ready" ? el("div", {},
      el("p", { text: aw("modelCount", { count: row.models.length }) }),
      row.models.length ? el("ul", {}, row.models.map((model) => el("li", { text: model }))) : null) : null,
    actions(...["login", "logout"].map((operation) => el("button", {
      class: "btn", type: "button", text: aw(operation), disabled: !row.cli,
      onclick: (event) => changeAccount(event.currentTarget, "auth", { provider: row.id, operation }),
    })))));
  const keys = el("section", { class: "card parity-card accounts-keys" },
    el("h2", { text: aw("apiKeys") }),
    el("p", { text: aw(data.storage_error ? "storageError" : "keyHelp") }),
    el("div", { class: "parity-grid" }, data.providers.map((row) => providerForm(row, data.storage_error))));
  view.replaceChildren(el("div", { class: "parity-grid" }, ...accounts), keys);
}

function providerForm(row, disabled) {
  const input = el("input", { type: "password", autocomplete: "off", spellcheck: "false",
    maxlength: 4096, pattern: "[!-~]+", required: true, disabled });
  const onsubmit = (event) => {
    event.preventDefault();
    const key = input.value;
    input.value = "";
    void changeAccount(event.submitter, "save-key", { provider: row.id, key });
  };
  return el("form", { class: "parity-fields", onsubmit },
    el("h3", { text: row.id }),
    el("p", { text: aw(row.enabled ? "executorEnabled" : "executorDisabled") }),
    el("p", { text: row.mask ? aw("keyModified", { mask: row.mask, date: new Date(row.modified).toLocaleString(state.ui.lang) })
      : aw("keyMissing") }),
    el("label", { class: "parity-field" }, el("span", { text: aw("newKey") }), input),
    actions(el("button", { class: "btn", type: "submit", text: aw("save"), disabled }),
      el("button", { class: "btn", type: "button", text: aw("remove"), disabled: !row.mask || disabled,
        onclick: (event) => {
          if (window.confirm(aw("confirmRemove", { provider: row.id }))) {
            input.value = "";
            void changeAccount(event.currentTarget, "remove-key", { provider: row.id });
          }
        } })));
}

async function changeAccount(button, action, body) {
  const notice = $("accounts-note");
  if (button) button.disabled = true;
  try {
    await api(`/api/accounts/${action}`, { method: "POST", body });
    notice.textContent = aw({ auth: "terminalOpened", "save-key": "keySaved", "remove-key": "keyRemoved" }[action]);
    if (action !== "auth") await refreshAccounts(true);
  } catch {
    notice.textContent = aw("failed");
  } finally {
    if (button) button.disabled = false;
  }
}
