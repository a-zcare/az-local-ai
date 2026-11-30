#!/usr/bin/env python3
"""Plan a queue from a request: model draft → validation → confirmation → pending/*.md.

A plan is JSON in ``RUNNER_HOME/plans/<id>.json``. It becomes runner tasks only
after the user confirms it, and every task keeps the existing pending format
(REPO/AGENT/OUTPUT/VERIFY headers) plus optional ROLE/EXECUTOR/REQUIRES lines.
"""
from contextlib import ExitStack
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

import executors
import handoff
import queue_state

TASK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
PLAN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_TASKS = 60
PLAN_TIMEOUT = int(os.getenv("AZ_PLAN_TIMEOUT", "600"))

PROMPT = """You are planning work for an autonomous coding queue. Do not edit files or run commands.
Turn the request below into a JSON plan and print ONLY that JSON object, no prose, no code fence.
Schema:
{"title": str,
 "tasks": [{"id": "kebab-case-unique", "title": str, "prompt": "full instructions for the executor",
            "priority": 1-5 (1 = most important), "depends_on": ["task ids"],
            "role": one of ROLES, "executor": "auto" or one of EXECUTORS,
            "critical": true if mistakes would be costly (security, data, releases, remote state),
            "acceptance": ["verifiable completion criteria"],
            "verify": "optional shell check run in the repository, or empty",
            "subtasks": [{"id": str, "title": str, "prompt": str, "role": str, "executor": "auto",
                          "acceptance": [str]}]}]}
Rules: no dependency cycles; dependencies only on earlier-defined ids; keep tasks small and
independent where possible; use role "tests" or "audit" only for checking work; never plan paid
services, deletion of repositories or branches, force push, history rewrites or secret handling.
Request:
"""


class PlanError(ValueError):
    pass


def plans_dir(root):
    path = Path(root) / "plans"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def slug(text, limit=40):
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")
    return value or "task"


def extract_json(text):
    """The last top-level JSON object in model output (tolerates prose and fences)."""
    decoder = json.JSONDecoder()
    found = None
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(value, dict) and "tasks" in value:
            found = value
    if found is None:
        raise PlanError("model output contains no plan JSON")
    return found


def planning_command(ident, entry):
    override = os.getenv("AZ_PLAN_CMD")
    if override:
        return shlex.split(override)
    if entry["backend"] == "claude":
        return ["claude", "-p", "--max-turns", "3", "--permission-mode", "plan"]
    if entry["backend"] == "codex":
        return ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check"]
    if entry["backend"] == "command" and entry.get("argv"):
        return list(entry["argv"])
    raise PlanError(f"{ident} cannot plan")


def call_model(root, request, order=None, attempts_log=None):
    """Ask analysis executors in order (Claude, then Codex by default) for a plan."""
    from runner import classify  # same quota/auth classification as the queue

    order = order or executors.order_for("analysis")
    registry = executors.load()
    order = [ident for ident in order if not (registry[ident]["local"] or registry[ident]["paid"])]
    if os.getenv("AZ_PLAN_CMD"):
        order = order[:1] or ["stub"]
    if not order:
        raise PlanError("no enabled analysis executor (Claude/Codex) for planning")
    workdir = plans_dir(root) / ".work"
    workdir.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items() if key not in (
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL",
        "ANTHROPIC_BASE_URL", "DEEPSEEK_API_KEY", "CLAUDECODE")}
    roles = ", ".join(executors.ROLES)
    names = ", ".join(sorted(registry))
    prompt = PROMPT.replace("ROLES", roles).replace("EXECUTORS", names) + request
    errors = []
    for ident in order:
        argv = planning_command(ident, registry.get(ident, {"backend": "command", "argv": []}))
        try:
            done = subprocess.run(argv + [prompt], cwd=workdir, env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=PLAN_TIMEOUT)
        except FileNotFoundError:
            errors.append(f"{ident}: CLI unavailable")
            continue
        except subprocess.TimeoutExpired:
            errors.append(f"{ident}: timeout")
            continue
        output = done.stdout + "\n" + done.stderr
        if attempts_log:
            with open(attempts_log, "a", encoding="utf-8") as stream:
                print(f"== {ident} rc={done.returncode}\n{output}", file=stream)
        kind = classify(output.splitlines()[-80:], done.returncode, int(time.time()))[0]
        if kind != "ok":
            errors.append(f"{ident}: {kind}")
            continue
        try:
            plan = extract_json(done.stdout)
        except PlanError as error:
            errors.append(f"{ident}: {error}")
            continue
        plan["planner"] = ident
        return plan
    raise PlanError("planning failed: " + "; ".join(errors))


def split_list(request):
    """Deterministic plan without a model: one task per list line or paragraph."""
    lines = [line.strip() for line in request.splitlines()]
    items = [re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line) for line in lines
             if re.match(r"^(?:[-*•]|\d+[.)])\s+", line)]
    if not items:
        items = [block.strip() for block in re.split(r"\n\s*\n", request) if block.strip()]
    tasks, seen = [], set()
    for index, item in enumerate(items, 1):
        ident = slug(item.splitlines()[0], 32)
        while ident in seen:
            ident = f"{ident[:28]}-{index}"
        seen.add(ident)
        tasks.append({"id": ident, "title": item.splitlines()[0][:120], "prompt": item,
                      "priority": 3, "depends_on": [], "role": "coding", "executor": "auto",
                      "critical": False, "acceptance": ["The request in the prompt is done and checked."]})
    return {"title": tasks[0]["title"] if len(tasks) == 1 else f"{len(tasks)} tasks", "tasks": tasks,
            "planner": "list"}


def _cycle(graph):
    state, stack = {}, []

    def visit(node):
        state[node] = 1
        stack.append(node)
        for target in graph[node]:
            if state.get(target) == 1:
                return stack[stack.index(target):] + [target]
            if not state.get(target):
                found = visit(target)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in graph:
        if not state.get(node):
            found = visit(node)
            if found:
                return found
    return None


def normalise(plan, allow_weak=False):
    """Validate a plan and return (plan, flat task list in execution order).

    Rejects cycles, unknown or duplicate ids, bad roles, executors and
    priorities, and critical tasks on weak local models without permission.
    """
    if not isinstance(plan, dict) or not isinstance(plan.get("tasks"), list) or not plan["tasks"]:
        raise PlanError("plan must contain a non-empty tasks list")
    registry = executors.load()
    flat, ids = [], set()

    def check(item, where, parent=None):
        if not isinstance(item, dict):
            raise PlanError(f"{where}: task must be an object")
        ident = item.get("id")
        if not isinstance(ident, str) or not TASK_ID.match(ident):
            raise PlanError(f"{where}: id must be kebab-case (a-z, 0-9, '-')")
        full = f"{parent}--{ident}" if parent else ident
        if full in ids:
            raise PlanError(f"{where}: duplicate id {full}")
        ids.add(full)
        for field in ("title", "prompt"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise PlanError(f"{full}: {field} is required")
        role = item.get("role", "coding")
        if role not in executors.ROLES:
            raise PlanError(f"{full}: role must be one of {', '.join(executors.ROLES)}")
        executor = item.get("executor") or "auto"
        if executor != "auto" and executor not in registry:
            raise PlanError(f"{full}: unknown executor {executor}")
        priority = item.get("priority", 3)
        if not isinstance(priority, int) or isinstance(priority, bool) or not 1 <= priority <= 5:
            raise PlanError(f"{full}: priority must be 1..5")
        acceptance = item.get("acceptance") or []
        if isinstance(acceptance, str):
            acceptance = [acceptance]
        if not acceptance or not all(isinstance(line, str) and line.strip() for line in acceptance):
            raise PlanError(f"{full}: acceptance criteria are required")
        critical = bool(item.get("critical", False))
        if executor != "auto":
            entry = registry[executor]
            if entry.get("local") and entry.get("kind") != "images":
                if role not in executors.LOCAL_ROLES:
                    raise PlanError(f"{full}: local model {executor} may only take audit/tests")
                if critical and not allow_weak:
                    raise PlanError(f"{full}: critical task assigned to weak model {executor} "
                                    "(use --allow-weak to permit)")
        verify = item.get("verify") or ""
        if not isinstance(verify, str) or "\n" in verify:
            raise PlanError(f"{full}: verify must be a one-line command")
        rules = item.get("handoff_on") or ""
        try:
            handoff.parse_rules(rules)
        except ValueError as error:
            raise PlanError(f"{full}: {error}") from None
        timeout = item.get("timeout_min") or ""
        if timeout != "" and (not isinstance(timeout, int) or not 1 <= timeout <= 1440):
            raise PlanError(f"{full}: timeout_min must be 1..1440")
        depends = item.get("depends_on") or []
        if not isinstance(depends, list) or not all(isinstance(dep, str) for dep in depends):
            raise PlanError(f"{full}: depends_on must be a list of ids")
        return {"name": full, "id": ident, "title": item["title"].strip(), "prompt": item["prompt"].strip(),
                "role": role, "executor": executor, "priority": priority, "critical": critical,
                "acceptance": [line.strip() for line in acceptance], "verify": verify.strip(),
                "depends_on": list(depends), "parent": parent,
                "fallback": [x for x in (item.get("fallback") or []) if isinstance(x, str)],
                "confirm": item.get("confirm") or "", "stage": item.get("stage") or "",
                "handoff_on": rules, "timeout_min": timeout}

    top = []
    for index, item in enumerate(plan["tasks"], 1):
        task = check(item, f"task {index}")
        subtasks = item.get("subtasks") or []
        if not isinstance(subtasks, list):
            raise PlanError(f"{task['name']}: subtasks must be a list")
        children = []
        for sub_index, sub in enumerate(subtasks, 1):
            child = check({"priority": task["priority"], "critical": task["critical"], **sub},
                          f"{task['name']} subtask {sub_index}", parent=task["name"])
            if child["depends_on"]:
                raise PlanError(f"{child['name']}: subtasks run in listed order; remove depends_on")
            children.append(child)
        top.append((task, children))
    if len(ids) > MAX_TASKS:
        raise PlanError(f"plan has {len(ids)} tasks; the limit is {MAX_TASKS}")
    for for_task, children in top:
        flat.extend(children)
        flat.append(for_task)
    names = {task["name"] for task in flat}
    top_ids = {task["name"] for task, _ in top}
    graph = {task["name"]: [] for task in flat}
    for task, children in top:
        for dep in task["depends_on"]:
            if dep not in top_ids:
                raise PlanError(f"{task['name']}: unknown dependency {dep}")
            if dep == task["name"]:
                raise PlanError(f"{task['name']}: depends on itself")
        previous = None
        for child in children:
            # The first subtask waits for the parent's dependencies, then they chain.
            child["depends_on"] = [previous] if previous else list(task["depends_on"])
            previous = child["name"]
        task["depends_on"] = list(task["depends_on"]) + [child["name"] for child in children]
    for task in flat:
        graph[task["name"]] = [dep for dep in task["depends_on"] if dep in names]
    cycle = _cycle(graph)
    if cycle:
        raise PlanError("dependency cycle: " + " -> ".join(cycle))
    return plan, topological(flat)


def topological(flat):
    """Dependencies first; among ready tasks, higher priority (lower number) first."""
    remaining = {task["name"]: task for task in flat}
    position = {task["name"]: index for index, task in enumerate(flat)}
    ordered = []
    while remaining:
        ready = [task for task in remaining.values()
                 if all(dep not in remaining for dep in task["depends_on"])]
        ready.sort(key=lambda task: (task["priority"], position[task["name"]]))
        chosen = ready[0]
        ordered.append(chosen)
        del remaining[chosen["name"]]
    return ordered


def create(root, plan, repo, prefix=None, allow_weak=False, source="request", request=""):
    plan, ordered = normalise(plan, allow_weak)
    repo = Path(repo).expanduser().resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = prefix or f"p{datetime.now().strftime('%m%d%H%M')}"
    if not PLAN_ID.match(prefix):
        raise PlanError("prefix must be kebab-case")
    ident = f"{prefix}-{slug(plan.get('title') or 'plan', 24)}-{stamp[-6:]}"
    document = {"id": ident, "status": "draft", "created_at": stamp, "repo": str(repo),
                "prefix": prefix, "allow_weak": allow_weak, "source": source,
                "request": request, "plan": plan, "tasks": ordered}
    path = plans_dir(root) / f"{ident}.json"
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    temp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return document


def load_plan(root, ident):
    if not PLAN_ID.match(ident or ""):
        raise PlanError("invalid plan id")
    path = plans_dir(root) / f"{ident}.json"
    if not path.is_file():
        raise PlanError(f"plan {ident} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def task_name(document, task):
    return f"{document['prefix']}-{task['name']}"


def summary(document):
    lines = [f"План {document['id']} ({document['status']}): {document['plan'].get('title', '')}",
             f"Репозиторий: {document['repo']}", f"Источник: {document.get('plan', {}).get('planner', document['source'])}", ""]
    for index, task in enumerate(document["tasks"], 1):
        name = task_name(document, task)
        indent = "    " if task["parent"] else ""
        deps = ", ".join(f"{document['prefix']}-{dep}" for dep in task["depends_on"]) or "—"
        lines.append(f"{index:>2}. {indent}{name} [P{task['priority']}] роль={task['role']} "
                     f"исполнитель={task['executor']}{' КРИТИЧНО' if task['critical'] else ''}")
        lines.append(f"    {indent}{task['title']}")
        lines.append(f"    {indent}после: {deps}")
        for criterion in task["acceptance"]:
            lines.append(f"    {indent}✓ {criterion}")
        if task["verify"]:
            lines.append(f"    {indent}VERIFY (будет выполнено локально): {task['verify']}")
        if task.get("confirm"):
            lines.append(f"    {indent}ПОДТВЕРЖДЕНИЕ перед этапом: {task['confirm']}")
    return "\n".join(lines)


def render_task(document, task):
    name = task_name(document, task)
    header = [f"REPO={document['repo']}", "AGENT=auto", f"ROLE={task['role']}",
              f"EXECUTOR={task['executor']}",
              f"OUTPUT=.az/results/{name}.md", f"PLAN={document['id']}"]
    if task["verify"]:
        header.append(f"VERIFY={task['verify']}")
    if task["depends_on"]:
        header.append("REQUIRES=" + " ".join(f"{document['prefix']}-{dep}" for dep in task["depends_on"]))
    if task["critical"]:
        header.append("CRITICAL=yes")
    elif task["role"] in executors.LOCAL_ROLES:
        header.append("LOCAL_OK=yes")
    if document.get("allow_weak"):
        header.append("ALLOW_WEAK=yes")
    if task.get("fallback"):
        header.append("FALLBACK=" + ",".join(task["fallback"]))
    if task.get("confirm"):
        header.append("CONFIRM=" + " ".join(task["confirm"].split()))
    if task.get("stage"):
        header.append(f"STAGE={task['stage']}")
    for key in ("HANDOFF_ON", "TIMEOUT_MIN"):
        if task.get(key.lower()):
            header.append(f"{key}={task[key.lower()]}")
    criteria = "\n".join(f"- {line}" for line in task["acceptance"])
    body = (f"{task['title']}\n\n{task['prompt']}\n\nAcceptance criteria:\n{criteria}\n\n"
            f"Write a short result (what was done, checks, remaining work) to .az/results/{name}.md.")
    if task["parent"] is None and any(other["parent"] == task["name"] for other in document["tasks"]):
        body += "\nThis task integrates its subtasks: check their results and finish the remaining work."
    return "\n".join(header) + "\n\n" + body + "\n"


def confirm(root, ident):
    """Turn a confirmed plan into pending/*.md and register order and priority."""
    root = Path(root)
    if not PLAN_ID.fullmatch(ident or ""):
        raise PlanError("invalid plan id")
    with handoff.task_lock(root, f"plan:{ident}"):
        return confirm_locked(root, ident)


def confirm_locked(root, ident):
    document = load_plan(root, ident)
    if document["status"] != "draft":
        raise PlanError(f"plan {ident} is already {document['status']}")
    normalise(document["plan"], document.get("allow_weak", False))
    pending = root / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    names = [task_name(document, task) for task in document["tasks"]]
    path = plans_dir(root) / f"{ident}.json"
    document["status"] = "queued"
    document["queued_at"] = datetime.now().strftime("%Y%m%d-%H%M%S")
    written = []
    with ExitStack() as locks, tempfile.TemporaryDirectory(prefix=".plan-", dir=pending) as staging:
        staging = Path(staging)
        for name in sorted(names):
            locks.enter_context(handoff.task_lock(root, name))
            for folder in ("pending", "done", "failed"):
                if (root / folder / f"{name}.md").exists():
                    raise PlanError(f"task {name} already exists in {folder}/")
        for task, name in zip(document["tasks"], names):
            (staging / f"{name}.md").write_text(render_task(document, task), encoding="utf-8")
        temp = path.with_name(f".{path.name}.{os.getpid()}")
        try:
            temp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            with queue_state.transaction(root) as data:
                for task, name in zip(document["tasks"], names):
                    target = pending / f"{name}.md"
                    os.link(staging / target.name, target)
                    written.append(target)
                    data["tasks"][name] = {
                        "status": "pending", "priority": task["priority"], "role": task["role"],
                        "executor": task["executor"], "attempt": 0, "plan": ident,
                        "next_step": "waiting for dependencies" if task["depends_on"] else "ready",
                        "updated_at": queue_state.iso(time.time()),
                    }
                    if name not in data["order"]:
                        data["order"].append(name)
            temp.replace(path)
        except OSError:
            for target in written:
                target.unlink(missing_ok=True)
            temp.unlink(missing_ok=True)
            raise
    return names
