"use strict";

const rw = (key, vars) => t(`runnerWindow.${key}`, vars);
const rwOption = (value, text) => el("option", { value, text });
let runnerHome = "";
let runnerPane = "queue";

function rwInput(value = "", attrs = {}) {
  return el("input", { type: "text", value, ...attrs });
}

function rwText(value = "", rows = 4) {
  return el("textarea", { rows }, value);
}

function rwField(key, input) {
  const label = rw(key);
  input.setAttribute("aria-label", label);
  return el("label", { class: "parity-field" }, el("span", { text: label }), input);
}

function rwButton(key, handler, className = "btn") {
  return el("button", { type: "button", class: className, text: rw(key), onclick: handler });
}

function rwCard(key, ...children) {
  return el("section", { class: "card runner-card" }, el("h2", { text: rw(key) }), ...children);
}

function rwActions(...children) {
  return el("div", { class: "parity-actions" }, children);
}

function rwCheck(text, description = "") {
  const input = el("input", { type: "checkbox" });
  const label = el("label", { class: "parity-check" }, input, el("span", {}, text,
    description ? el("small", { class: "runner-help", text: description }) : null));
  return { input, label };
}

function rwSelect(options, value = "") {
  const input = el("select", {}, options.map(([id, name]) => rwOption(id, name)));
  if (options.some(([id]) => id === value)) input.value = value;
  return input;
}

function rwOptions(input, options, value = input.value) {
  if ([...input.options].map((item) => [item.value, item.text]).join() !== options.join()) {
    input.replaceChildren(...options.map(([id, name]) => rwOption(id, name)));
    if (options.some(([id]) => id === value)) input.value = value;
  }
}

function rwTable(labels, rows, caption) {
  if (!rows.length) return el("p", { class: "muted", text: rw("empty") });
  const cell = (content, tag, attrs) => el(tag, attrs, content instanceof Node ? content : String(content ?? "—"));
  return el("div", { class: "runner-table", tabindex: 0, role: "region", "aria-label": rw(caption) },
    el("table", {}, el("thead", {}, el("tr", {}, labels.map((name) => cell(rw(name), "th", { scope: "col" })))),
      el("tbody", {}, rows.map((row) => el("tr", {}, row.map((content) => cell(content, "td", {})))))));
}

function rwOutput(text) {
  return el("pre", { class: "runner-output", tabindex: 0, text });
}

function runnerView() {
  const root = el("div", { id: "runner-window", class: "runner-window" });
  const picker = rwSelect([]);
  const note = el("p", { class: "muted runner-notice", role: "status" });
  const panel = el("div", { class: "runner-panel" });
  const tabs = ["queue", "newTask", "plans", "scenarios"];
  let details, catalog, library, renderedPane, selected, inFlight = false;

  function message(text = "", error = false) {
    note.textContent = text;
    note.classList.toggle("runner-error", error);
  }

  function call(action, data) {
    const endpoint = `/api/runner-window/${action}`;
    const home = selected;
    return data === undefined
      ? api(`${endpoint}?${new URLSearchParams({ runner: home })}`)
      : api(endpoint, { method: "POST", body: { ...data, runner: home } });
  }

  async function act(button, operation) {
    const home = selected;
    if (inFlight) return;
    inFlight = true;
    picker.disabled = true;
    tabButtons.forEach((tab) => { tab.disabled = true; });
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    message(rw("working"));
    try {
      const result = await operation();
      if (root.isConnected && selected === home) message(result?.output || rw("saved"));
    } catch (error) {
      if (root.isConnected && selected === home) message(error.message, true);
    } finally {
      inFlight = false;
      picker.disabled = !picker.options.length;
      tabButtons.forEach((tab) => { tab.disabled = false; });
      button.disabled = false;
      button.removeAttribute("aria-busy");
      if (root.isConnected && selected === home) await update();
    }
  }

  const tabButtons = tabs.map((key) => rwButton(key, () => {
    if (key === runnerPane) return;
    runnerPane = key;
    showPane();
    update();
  }));
  const navigation = el("div", { class: "runner-tabs", role: "group", "aria-label": rw("navigate") }, tabButtons);
  picker.addEventListener("change", () => {
    runnerHome = picker.value;
    update();
  });
  root.append(el("div", { class: "runner-toolbar" }, rwField("choose", picker), navigation), note, panel);

  let queueControls;
  function showPane() {
    tabButtons.forEach((button, index) => button.setAttribute("aria-pressed", String(tabs[index] === runnerPane)));
    navigation.hidden = !selected;
    panel.replaceChildren();
    renderedPane = null;
    if (!selected) {
      panel.append(rwCard("queue", el("p", { class: "muted", text: t("status.noRunners") })));
      return;
    }
    if (runnerPane === "queue") {
      queueControls = queuePane();
      panel.append(queueControls.node);
      renderedPane = runnerPane;
      return;
    }
    if (!catalog || !library || !details) {
      panel.append(el("p", { class: "muted", text: t("status.loading") }));
      return;
    }
    const views = { newTask: taskPane, plans: planPane, scenarios: scenarioPane };
    panel.append(views[runnerPane]());
    renderedPane = runnerPane;
  }

  let detailsPending, statsPending, catalogPending, lastStats;
  let refreshing = 0;
  let revision = 0;
  function reset(home) {
    selected = home;
    revision += 1;
    details = catalog = library = queueControls = null;
    detailsPending = statsPending = catalogPending = null;
    lastStats = null;
    refreshing = 0;
    message();
    showPane();
  }

  async function update() {
    if (!root.isConnected) return;
    const runners = state.status?.runners || [];
    if (state.status?.error || !state.status) {
      if (selected === undefined) reset("");
      if (state.status?.error) message(state.status.error, true);
      return;
    }
    const home = runners.find((item) => item.home === runnerHome)?.home || runners[0]?.home || "";
    rwOptions(picker, runners.map(({ home: path, name }) => [path, name]), home);
    picker.disabled = inFlight || !home;
    if (selected !== home) reset(home);
    if (!home) return;
    const controls = runnerPane === "queue" ? queueControls : null;
    const requestRevision = revision;
    if (!detailsPending) {
      const attempt = controls?.attempt.input.checked || false;
      const query = new URLSearchParams({ runner: home, attempt: String(attempt) });
      detailsPending = api(`/api/runner-window/details?${query}`).then((result) => {
        if (requestRevision !== revision || !root.isConnected) return;
        details = result;
        if (runnerPane === "queue") queueControls?.paint(result);
        else if (renderedPane !== runnerPane) showPane();
      }).catch((error) => {
        if (requestRevision === revision && root.isConnected) message(error.message, true);
      }).finally(() => { if (requestRevision === revision) detailsPending = null; });
    }
    if (controls && !statsPending && Date.now() > refreshing) {
      refreshing = Date.now() + 15000;
      statsPending = call("stats").then((result) => {
        if (requestRevision !== revision || !root.isConnected) return;
        lastStats = result;
        if (runnerPane === "queue") queueControls?.stats(result);
      }).catch((error) => {
        if (requestRevision === revision && queueControls === controls) controls.statsError(error.message);
      }).finally(() => { if (requestRevision === revision) statsPending = null; });
    }
    if ((runnerPane !== "queue" || details?.queue.pending.length || details?.queue.failed.length) &&
        !catalogPending && (!catalog || !library)) {
      catalogPending = Promise.all([call("catalog"), api("/api/settings/roles")]).then(([nextCatalog, nextLibrary]) => {
        if (requestRevision !== revision || !root.isConnected) return;
        catalog = nextCatalog;
        library = nextLibrary;
        if (renderedPane !== runnerPane) showPane();
        else if (runnerPane === "queue" && details) queueControls.paint(details);
      }).catch((error) => {
        if (requestRevision === revision && root.isConnected) message(error.message, true);
      }).finally(() => { if (requestRevision === revision) catalogPending = null; });
    }
    await detailsPending;
  }
  root.refreshRunner = update;

  function queuePane() {
    const status = el("p", { class: "runner-status", text: t("status.loading") });
    const attempt = rwCheck(rw("attemptLog"));
    const logName = el("p", { class: "muted" });
    const log = rwOutput("");
    log.setAttribute("aria-label", rw("liveLog"));
    attempt.input.addEventListener("change", () => {
      Promise.resolve(detailsPending).then(update);
    });
    const statsBody = el("div", {}, el("p", { class: "muted", text: t("status.loading") }));
    const controls = {};
    for (const action of ["pause", "resume", "stop", "start"]) {
      controls[action] = rwButton(action, (event) => {
        if (action === "stop" && !window.confirm(p("runner.stopConfirm"))) return;
        act(event.currentTarget, () => call(action, {}));
      }, action === "stop" ? "btn danger" : "btn");
      controls[action].disabled = true;
    }
    const filters = rwSelect([
      ["pending", rw("pending")], ["done", rw("done")], ["failed", rw("failed")], ["holds", rw("holds")],
    ]);
    const tasks = rwSelect([]);
    const list = el("div");
    const holds = el("div");
    const limits = el("div");
    const editor = el("div", { class: "runner-form" });
    const inbox = el("div", { class: "runner-form" });
    let drawnList, drawnHolds, drawnInbox, drawnLimits, editorTask = "";
    let drawnSelection;

    function paintList(data) {
      const folder = filters.value;
      const rows = folder === "holds" ? [] : data.queue[folder];
      const listKey = JSON.stringify([folder, rows, data.holds]);
      if (drawnList !== listKey) {
        drawnList = listKey;
        if (folder === "holds") {
          list.replaceChildren(rwTable(["task", "reason"], Object.entries(data.holds), "holds"));
        } else {
          list.replaceChildren(rwTable(["task", "status", "priority", "executor", "next"], rows.map((row) => [
            [row.id, row.title].filter(Boolean).join(" · "), t(`runner.${row.status || folder}`), folder === "pending" ? row.priority ?? 3 : "—",
            row.executor, row.next_step || "—",
          ]), folder));
        }
      }
      const selectable = folder === "pending" || folder === "failed";
      tasks.parentElement.hidden = !selectable || !rows.length;
      rwOptions(tasks, [[ "", rw("selectTask") ], ...rows.map(({ id, title }) => [id, title ? `${title} · ${id}` : id])]);
      const current = selectable && rows.find(({ id }) => id === tasks.value);
      const choicesKey = JSON.stringify([folder, current?.id, current?.requires, current?.priority, !!catalog]);
      if (drawnSelection !== choicesKey && (!editor.contains(document.activeElement) || editorTask !== tasks.value)) {
        drawnSelection = choicesKey;
        editorTask = tasks.value;
        editor.replaceChildren();
        if (current) editTask(current, folder, data);
      }
    }

    function editTask(row, folder, data) {
      const send = (action, fields = () => ({})) => (event) =>
        act(event.currentTarget, () => call(action, { task: row.id, ...fields() }));
      const target = rwSelect([["", rw("selectExecutor")], ...(catalog?.executors || [])
        .filter((entry) => entry.active).map((entry) => [entry.id, entry.id])]);
      const next = rwInput();
      const handoff = rwButton("handoff", send("handoff", () => ({ to: target.value, next: next.value })));
      handoff.disabled = true;
      target.addEventListener("change", () => { handoff.disabled = !target.value; });
      if (folder === "failed") {
        editor.append(rwButton("retry", send("retry"), "btn ok"));
      } else {
        const priority = rwSelect([1, 2, 3, 4, 5].map((value) => [String(value), value]), String(row.priority ?? 3));
        const requires = rwInput(row.requires.join(" "));
        const position = rwSelect(["first", "last", "before", "after"].map((value) => [value, rw(value)]));
        const anchor = rwSelect(data.queue.pending.filter((item) => item.id !== row.id && (item.priority ?? 3) === (row.priority ?? 3))
          .map(({ id }) => [id, id]));
        const anchorField = rwField("anchor", anchor);
        anchorField.hidden = true;
        position.addEventListener("change", () => { anchorField.hidden = !["before", "after"].includes(position.value); });
        editor.append(
          rwActions(rwField("priority", priority), rwButton("savePriority",
            send("queue-priority", () => ({ priority: Number(priority.value) })))),
          rwActions(rwField("dependencies", requires), rwButton("saveDependencies",
            send("queue-dependencies", () => ({ requires: requires.value.split(/\s+/).filter(Boolean) })))),
          rwActions(rwField("position", position), anchorField, rwButton("move",
            send("queue-move", () => ({ position: position.value, anchor: anchor.value })))),
          rwActions(rwButton("queuePause", send("queue-pause")), rwButton("queueResume", send("queue-resume"))));
      }
      editor.append(rwActions(rwField("executor", target), rwField("next", next), handoff));
    }

    filters.addEventListener("change", () => {
      tasks.value = "";
      if (details) paintList(details);
    });
    tasks.addEventListener("change", () => { if (details) paintList(details); });

    function paint(data) {
      const current = data.current;
      const shown = data.active ? current : null;
      const date = shown?.started_at ? new Date(shown.started_at * 1000).toLocaleString(state.ui.lang) : "";
      const mode = data.paused ? (shown?.status === "running" ? "pausing" : "paused") : current.status;
      status.textContent = [t(`runner.${mode}`), shown?.task, shown?.agent, shown?.attempt && `#${shown.attempt}`,
        date, elapsedText(shown?.started_at)].filter(Boolean).join(" · ");
      controls.pause.hidden = controls.resume.hidden = !state.ui.features.runnerPause;
      controls.pause.disabled = inFlight || data.paused || !!state.session;
      controls.resume.disabled = inFlight || !data.paused || !!state.session;
      controls.start.disabled = inFlight || data.active || !!state.session;
      controls.stop.disabled = inFlight || !data.active || !!state.session;
      logName.textContent = data.log.name;
      const text = data.log.text || rw("noLog");
      if (log.textContent !== text) {
        const stick = log.scrollTop + log.clientHeight >= log.scrollHeight - 10;
        log.textContent = text;
        if (stick) log.scrollTop = log.scrollHeight;
      }
      const limitsKey = JSON.stringify(data.agents);
      if (drawnLimits !== limitsKey) {
        drawnLimits = limitsKey;
        limits.replaceChildren(rwTable(["executor", "status", "retryAt", "resetAt"],
          data.agents.map((agent) => [agent.id, state.dict[`agent.${agent.state}`] || agent.state, timeText(agent.retry_at) || "—",
          timeText(agent.reset_at) || "—"]), "limits"));
      }
      const holdsKey = JSON.stringify(data.holds);
      if (drawnHolds !== holdsKey) {
        drawnHolds = holdsKey;
        holds.textContent = rw("holdCount", { count: Object.keys(data.holds).length });
      }
      const inboxKey = JSON.stringify(data.questions);
      if (drawnInbox !== inboxKey) {
        drawnInbox = inboxKey;
        inbox.replaceChildren(...data.questions.map((question) => el("div", {},
          el("strong", { text: question.task }), el("p", { text: question.question }),
          rwActions(...[true, false].map((approve) => rwButton(approve ? "approve" : "reject",
            (event) => act(event.currentTarget, () => call("answer", { task: question.task, approve }))))))));
      }
      paintList(data);
    }

    function stats(data) {
      const seconds = (value) => value == null ? "—" : rw("seconds", { count: value });
      const taskTimes = Object.entries(data.task_seconds || {});
      statsBody.replaceChildren(
        el("h3", { text: rw("daily") }),
        rwTable(["day", "done", "failed"], data.days.map((item) => [item.day, item.done, item.failed]), "daily"),
        el("h3", { text: rw("taskTime") }),
        rwTable(["task", "duration"], taskTimes.map(([task, duration]) => [task, seconds(duration)]), "taskTime"),
        el("h3", { text: rw("duration") }),
        rwTable(["task", "executor", "observed", "duration"],
          data.durations.map((item) => [item.task, item.agent, timeText(item.at), seconds(item.seconds)]), "duration"),
        el("h3", { text: rw("limits") }),
        rwTable(["executor", "observed", "retryAt", "scheduled", "observedWait"],
          data.limits.map((item) => [item.agent, timeText(item.at), timeText(item.retry_at),
            seconds(item.scheduled_seconds), seconds(item.waited_seconds)]), "limits"),
        el("h3", { text: rw("costs") }),
        data.costs.length ? rwTable(["executor", "amount", "currency"],
          data.costs.map((item) => [item.agent, item.amount, item.currency]), "costs")
          : el("p", { class: "muted", text: rw(data.paid_enabled ? "noCost" : "paidOff") }));
    }

    const desktopActions = [["connect", "start"], ["openQueue", "open-pending"], ["openLogs", "open-logs"]]
      .map(([key, action]) => rwButton(key, (event) => act(event.currentTarget, () =>
        api("/api/parity/runner", { method: "POST", body: { runner: selected, action } }))));
    const node = el("div", { class: "runner-panel" },
      rwCard("controls", status, rwActions(...Object.values(controls)), rwActions(...desktopActions),
        el("details", {}, el("summary", { text: rw("limits") }), limits)),
      rwCard("queue", rwActions(rwField("list", filters), rwField("task", tasks)), holds, list, editor,
        el("section", { class: "runner-inbox" }, el("h3", { text: rw("confirmations") }), inbox)),
      el("div", { class: "runner-monitor" },
        rwCard("liveLog", attempt.label, logName, log),
        rwCard("statistics", statsBody)));
    if (details) paint(details);
    if (lastStats) stats(lastStats);
    return { node, paint, stats, attempt,
      statsError: (text) => statsBody.replaceChildren(el("p", { class: "runner-error", text })) };
  }

  function projectField() {
    const field = rwInput(state.ui.defaults.folder || (state.parity.project === "~" ? "" : state.parity.project),
      { placeholder: state.parity.windows ? "C:\\Projects\\project / ~/project" : "~/project" });
    const button = rwButton("browse", (event) => {
      act(event.currentTarget, async () => {
        const result = await api("/api/parity/desktop", { method: "POST", body: { action: "select-folder" } });
        if (result.folder) {
          field.value = result.folder;
          field.dispatchEvent(new Event("input", { bubbles: true }));
        }
      });
    });
    return [field, rwActions(rwField("folder", field), button)];
  }

  function taskPane() {
    const templates = rwSelect([]);
    function refreshTemplates(value) {
      rwOptions(templates, [["", rw("chooseTemplate")],
        ...library.templates.map((item) => [item.id, libraryLabel(item)])], value);
    }
    refreshTemplates("");
    const [folder, project] = projectField();
    const title = rwInput("");
    const prompt = rwText("", 5);
    const goal = rwText("", 3);
    const verify = rwInput();
    const requires = rwInput();
    const permissions = rwSelect(["safe", "private", "approved"].map((key) => [key, rw(key)]), state.ui.defaults.permissions);
    const role = rwSelect(catalog.roles.map((key) => [key, rw(`role_${key}`)]), "coding");
    const order = [];
    const agentList = el("ol", { class: "runner-agent-list" });
    const agent = rwSelect([]);
    const addAgent = rwButton("add", () => {
      if (agent.value && !order.includes(agent.value)) {
        order.push(agent.value);
        paintOrder();
        invalidate();
      }
    });
    function paintOrder() {
      rwOptions(agent, [["", rw("selectExecutor")], ...catalog.executors
        .filter((entry) => entry.active && entry.roles.includes(role.value) && !order.includes(entry.id)).map((entry) => [entry.id, entry.id])]);
      agentList.replaceChildren(...order.map((id, index) => el("li", {}, el("strong", { text: id }),
        rwActions(...[["up", -1], ["down", 1], ["remove", 0]].map(([key, delta]) => {
          const button = rwButton(key, () => {
            order.splice(index, 1);
            if (delta) order.splice(index + delta, 0, id);
            paintOrder();
            invalidate();
          });
          button.disabled = index + delta < 0 || index + delta >= order.length;
          button.setAttribute("aria-label", `${rw(key)}: ${id}`);
          return button;
        })))));
    }
    function resetExecutorChoices() {
      const compatible = order.filter((id) => catalog.executors.some((entry) =>
        entry.id === id && entry.active && entry.roles.includes(role.value)));
      order.splice(0, order.length, ...compatible);
      paintOrder();
    }
    role.addEventListener("change", resetExecutorChoices);
    paintOrder();

    const skills = new Map();
    const roles = new Map();
    const skillItems = Object.entries(catalog.skills).sort(([left], [right]) => left.localeCompare(right)).map(([name, text]) => {
      const check = rwCheck(name, text);
      skills.set(name, check.input);
      return check.label;
    });
    for (const item of library.roles) {
      const check = rwCheck(libraryLabel(item), libraryValue(item, "description"));
      check.input.addEventListener("change", () => {
        if (check.input.checked && catalog.roles.includes(item.executor_role)) {
          role.value = item.executor_role;
          resetExecutorChoices();
        }
      });
      roles.set(item.id, check);
    }
    const groups = [["brief", "detailed"], ["en", "ru", "lv"], ["report", "code", "plan"], ["table"], ["checks"]];
    const formats = new Map();
    const checks = groups.flatMap((keys) => keys.map((key) => {
      const check = rwCheck(rw(`format_${key}`));
      formats.set(key, check.input);
      check.input.addEventListener("change", () => {
        if (check.input.checked) keys.filter((peer) => peer !== key).forEach((peer) => { formats.get(peer).checked = false; });
      });
      return check.label;
    }));
    const customFormat = rwSelect([["", rw("chooseFormat")], ...library.formats.map((item) => [item.id, libraryLabel(item)])]);
    const templateName = rwInput("");
    const result = el("div", { class: "runner-form" });
    let draft;
    function invalidate() {
      draft = undefined;
      result.replaceChildren();
    }
    function payload() {
      const chosen = library.roles.filter((item) => roles.get(item.id)?.input.checked);
      const chosenFormat = library.formats.find((item) => item.id === customFormat.value);
      return {
        folder: folder.value, title: title.value, prompt: prompt.value, goal: goal.value, verify: verify.value,
        requires: requires.value.split(/\s+/).filter(Boolean), permissions: permissions.value, executor_role: role.value,
        agents: [...order], skills: [...new Set([...Array.from(skills).filter(([, input]) => input.checked).map(([name]) => name),
          ...chosen.flatMap((item) => item.skills.filter((name) => !item.builtin || Object.hasOwn(catalog.skills, name)))])],
        formats: Array.from(formats).filter(([, input]) => input.checked).map(([key]) => key),
        role_rules: chosen.map((item) => [libraryValue(item, "name"), libraryValue(item, "description"), libraryValue(item, "rules")].filter(Boolean).join("\n")).join("\n\n"),
        format_rules: [...new Set((chosenFormat ? [chosenFormat] : chosen.map((item) =>
          library.formats.find((entry) => entry.id === item.format)))
          .filter(Boolean).map((item) => libraryValue(item, "instructions")))].join("\n\n"),
      };
    }
    const preview = rwButton("previewTask", (event) => act(event.currentTarget, async () => {
      const inputs = payload();
      const response = await call("task-preview", inputs);
      if (JSON.stringify(inputs) !== JSON.stringify(payload())) return;
      draft = { ...inputs, id: response.id, digest: response.digest };
      result.replaceChildren(el("h3", { text: `pending/${response.id}.md` }), rwOutput(response.text),
        rwButton("enqueue", (click) => act(click.currentTarget, async () => {
          if (!draft) return;
          const answer = await call("task-add", draft);
          invalidate();
          return { output: `${answer.folder}/${answer.task}.md` };
        }), "btn ok"));
    }), "btn ok");
    templates.addEventListener("change", () => {
      const custom = library.templates.find((item) => item.id === templates.value);
      if (custom) {
        const recipe = custom.runner || {};
        title.value = recipe.title || "";
        prompt.value = libraryValue(custom, "prompt");
        goal.value = libraryValue(custom, "runner")?.goal || recipe.goal || "";
        customFormat.value = custom.format;
        const executorRole = recipe.executor_role || library.roles.find((item) => item.id === custom.role)?.executor_role;
        role.value = catalog.roles.includes(executorRole) ? executorRole : "coding";
        for (const [id, check] of roles) check.input.checked = (recipe.roles || [custom.role]).includes(id);
        for (const [id, input] of skills) input.checked = (recipe.skills || []).includes(id);
        for (const [id, input] of formats) input.checked = (recipe.formats || []).includes(id);
        const candidates = Object.hasOwn(custom, "agent")
          ? [custom.agent, ...(recipe.agents || []).slice(1)].filter(Boolean) : recipe.agents || [];
        order.splice(0, order.length, ...new Set(candidates));
        resetExecutorChoices();
      }
      invalidate();
    });
    const saveTemplate = rwButton("saveTemplate", (event) => act(event.currentTarget, async () => {
      const name = templateName.value.trim();
      if (!name || !prompt.value.trim()) throw new Error(rw("templateRequired"));
      const matches = library.templates.filter((item) => !item.builtin && item.name === name);
      if (matches.length && !window.confirm(rw("replaceTemplate", { name }))) return;
      const id = matches[0]?.id || `runner-${Date.now().toString(36)}`;
      library = await api("/api/settings/roles", { method: "PUT", body: {
        revision: library.revision, collection: "templates", id,
        values: { name, description: "", prompt: prompt.value, format: customFormat.value, agent: order[0] || "",
          role: [...roles].find(([, check]) => check.input.checked)?.[0] || "",
          runner: { title: title.value, goal: goal.value, executor_role: role.value, agents: order,
            skills: [...skills].filter(([, input]) => input.checked).map(([id]) => id),
            roles: [...roles].filter(([, check]) => check.input.checked).map(([id]) => id),
            formats: [...formats].filter(([, input]) => input.checked).map(([id]) => id) } },
      } });
      refreshTemplates(id);
    }));
    const form = el("div", { class: "runner-form", oninput: (event) => {
      if (!result.contains(event.target) && event.target !== templateName) invalidate();
    } }, rwField("templates", templates), project, rwField("taskTitle", title), rwField("request", prompt),
    rwField("goal", goal), rwField("verify", verify), rwField("dependencies", requires),
    rwActions(rwField("permissions", permissions), rwField("executionRole", role)),
    el("details", {}, el("summary", { text: rw("skills") }),
      el("div", { class: "runner-choices" }, skillItems.length ? skillItems
        : el("p", { class: "muted", text: rw("noSkills") }))),
    el("fieldset", {}, el("legend", { text: rw("savedRoles") }),
      el("div", { class: "runner-choices" }, [...roles.values()].map((check) => check.label))),
    el("fieldset", {}, el("legend", { text: rw("format") }), el("div", { class: "runner-choices" }, checks),
      rwField("savedFormat", customFormat)),
    el("fieldset", {}, el("legend", { text: rw("executorOrder") }),
      rwActions(rwField("executor", agent), addAgent), agentList),
    rwActions(preview), result);
    return rwCard("newTask", form, el("details", {}, el("summary", { text: rw("saveTemplate") }),
      rwActions(rwField("templateName", templateName), saveTemplate)));
  }

  function planPane() {
    const [folder, project] = projectField();
    const request = rwText("", 6);
    const model = rwCheck(rw("useModel"), rw("useModelHelp"));
    const scenario = rwSelect([["", rw("noScenario")], ...catalog.scenarios.filter((item) => !item.error)
      .map((item) => [item.name, item.title || item.name])]);
    const result = el("div", { class: "runner-form" });
    const renderPlan = (document) => {
      result.replaceChildren(el("h3", { text: document.title }),
        ...document.tasks.map((item, index) => el("details", { open: index === 0 },
          el("summary", { text: item.task }), rwOutput(item.text))),
        rwButton("confirmPlan", (event) => act(event.currentTarget, async () => {
          const queued = await call("plan-confirm", { id: document.id });
          result.replaceChildren();
          return { output: rw("queued", { count: queued.tasks.length }) };
        }), "btn ok"));
    };
    scenario.addEventListener("change", () => { model.label.hidden = !!scenario.value; });
    model.label.hidden = !!scenario.value;
    return rwCard("plans", el("div", { class: "runner-form", oninput: (event) => {
      if (!result.contains(event.target)) result.replaceChildren();
    } }, project, rwField("scenario", scenario), rwField("planRequest", request), model.label,
    rwActions(rwButton("previewPlan", (event) => act(event.currentTarget, async () => {
      const inputs = { folder: folder.value, prompt: request.value, model: model.input.checked, scenario: scenario.value };
      result.replaceChildren();
      const document = await call("plan-preview", inputs);
      if (inputs.folder === folder.value && inputs.prompt === request.value && inputs.scenario === scenario.value &&
          inputs.model === model.input.checked) renderPlan(document);
    }), "btn ok")), result));
  }

  function scenarioPane() {
    const picker = rwSelect([["", rw("chooseScenario")], ...catalog.scenarios.map((item) => [item.name, item.title || item.name])]);
    const title = rwInput();
    const id = rwInput("", { pattern: "[a-z0-9][a-z0-9-]{0,31}" });
    const list = el("div", { class: "runner-form" });
    let original = {};
    let stages = [];
    const options = [["auto", rw("automatic")], ...catalog.executors.map((item) => [item.id, item.id])];
    const emptyStage = () => ({ id: "", role: "coding", executor: "auto" });
    function paintStages() {
      list.replaceChildren(...stages.map((stage, index) => {
        const ident = rwInput(stage.id);
        const titleInput = rwInput(stage.title || "");
        const role = rwSelect(catalog.roles.map((name) => [name, rw(`role_${name}`)]), stage.role);
        const savedRole = rwSelect([["", t("settings.none")],
          ...library.roles.map((item) => [item.id, libraryLabel(item)])], stage.saved_role || "");
        const savedFormat = rwSelect([["", t("settings.none")],
          ...library.formats.map((item) => [item.id, libraryLabel(item)])], stage.saved_format || "");
        function saveChoice(item, idKey, rulesKey, rules) {
          if (item) {
            stage[idKey] = item.id;
            stage[rulesKey] = rules;
          } else {
            delete stage[idKey];
            delete stage[rulesKey];
          }
        }
        savedRole.addEventListener("change", () => {
          const item = library.roles.find(({ id }) => id === savedRole.value);
          saveChoice(item, "saved_role", "role_rules", item ?
            [libraryValue(item, "description"), libraryValue(item, "rules"),
              item.skills.length ? t("runnerWindow.skillGuidance", { names: item.skills.join(", ") }) : ""]
              .filter(Boolean).join("\n") : "");
          if (catalog.roles.includes(item?.executor_role)) role.value = stage.role = item.executor_role;
          if (item?.format && library.formats.some(({ id }) => id === item.format)) {
            savedFormat.value = item.format;
            savedFormat.dispatchEvent(new Event("change"));
          }
        });
        savedFormat.addEventListener("change", () => {
          const item = library.formats.find(({ id }) => id === savedFormat.value);
          saveChoice(item, "saved_format", "format_rules", item ? libraryValue(item, "instructions") : "");
        });
        const executor = rwSelect(options, stage.executor || "auto");
        const fallback = rwInput(Array.isArray(stage.fallback) ? stage.fallback.join(", ") : stage.fallback || "");
        const question = rwInput(stage.confirm || "");
        const prompt = rwText(stage.prompt || "", 3);
        const acceptance = rwText(Array.isArray(stage.acceptance) ? stage.acceptance.join("\n") : stage.acceptance || "", 3);
        const verify = rwInput(stage.verify || "");
        const fields = { id: ident, title: titleInput, role, executor, fallback, confirm: question,
          prompt, acceptance, verify };
        for (const [key, input] of Object.entries(fields)) input.addEventListener("input", () => {
          if (key === "fallback") stage[key] = input.value.split(/[\s,]+/).filter(Boolean);
          else if (key === "acceptance") stage[key] = input.value.split("\n").filter((line) => line.trim());
          else if (input.value || key === "id") stage[key] = input.value;
          else delete stage[key];
        });
        const buttons = [["up", -1], ["down", 1], ["remove", 0]].map(([key, delta]) => {
          const button = rwButton(key, () => {
            stages.splice(index, 1);
            if (delta) stages.splice(index + delta, 0, stage);
            paintStages();
          });
          button.disabled = index + delta < 0 || index + delta >= stages.length;
          button.setAttribute("aria-label", `${rw(key)}: ${index + 1}`);
          return button;
        });
        return el("fieldset", { class: "runner-form" }, el("legend", { text: rw("stage", { count: index + 1 }) }),
          rwActions(rwField("stageId", ident), rwField("title", titleInput)),
          rwActions(rwField("executionRole", role), rwField("executor", executor), rwField("fallback", fallback)),
          rwActions(rwField("savedRole", savedRole), rwField("savedFormat", savedFormat)),
          rwField("request", prompt), rwField("goal", acceptance), rwField("verify", verify), rwField("confirmation", question),
          rwActions(...buttons));
      }));
    }
    const load = rwButton("loadScenario", async (event) => {
      await act(event.currentTarget, async () => {
        if (!picker.value) throw new Error(rw("chooseScenario"));
        const { scenario } = await api(`/api/runner-window/scenario-load?${new URLSearchParams({ runner: selected, name: picker.value })}`);
        original = scenario;
        id.value = scenario.name;
        title.value = scenario.title || "";
        stages = scenario.stages.map((stage) => ({ ...stage }));
        paintStages();
      });
    });
    const resetScenario = rwButton("newScenario", () => {
      original = {};
      id.value = "";
      title.value = "";
      picker.value = "";
      stages = [emptyStage()];
      paintStages();
    });
    const save = rwButton("saveScenario", (event) => act(event.currentTarget, async () => {
      const name = id.value.trim();
      if (catalog.scenarios.some((item) => !item.builtin && item.name === name) && !window.confirm(rw("replaceScenario", { name }))) return;
      await call("scenario-save", { name, scenario: { ...original, title: title.value, stages } });
      catalog = await call("catalog");
      rwOptions(picker, [["", rw("chooseScenario")], ...catalog.scenarios.map((item) => [item.name, item.title || item.name])], name);
    }), "btn ok");
    stages = [emptyStage()];
    paintStages();
    return rwCard("scenarios", el("div", { class: "runner-form" },
      rwActions(rwField("scenario", picker), load, resetScenario),
      rwActions(rwField("scenarioId", id), rwField("title", title)), list,
      rwActions(rwButton("addStage", () => { stages.push(emptyStage()); paintStages(); }), save)));
  }

  return [root];
}

function updateRunnerStatus() {
  $("runner-window")?.refreshRunner();
}
