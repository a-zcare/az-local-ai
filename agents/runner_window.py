"""JSON commands for the local Runner section. Requests are read from stdin."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from uuid import uuid4

import executors
import handoff
import miniyaml
import pipelines
import planner
import queue_state
import runner
import scenarios
import skill_kit
from status import runner_homes

ROOT = runner.ROOT
TASK_NAME = re.compile(r"[\w][\w.-]{0,179}", re.ASCII)
FORMAT_CHOICES = {
    "brief": "Keep the response concise.", "detailed": "Explain the work in detail.",
    "ru": "Write in Russian.", "en": "Write in English.", "lv": "Write in Latvian.",
    "report": "Write the result as a report.", "code": "Use code only in the result.",
    "plan": "Write the result as an implementation plan.",
    "table": "Include a summary table.", "checks": "List what was verified and the results.",
}
PERMISSIONS = {
    "safe": "Work locally. Remote changes are outside the scope of this task.",
    "private": "Limit remote changes to approved pushes and PRs on named private repositories.",
    "approved": "Perform only the named operations that the owner has approved in DECISIONS.md.",
}
MAX_REQUEST = 64 * 1024
STAT_DAYS = 30


def string(data, key, limit=4096, *, required=False, multiline=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"Invalid {key}.")
    if any(ord(char) < 32 and not (multiline and char in "\t\r\n") for char in value):
        raise ValueError(f"Invalid {key}.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"Enter {key}.")
    return value


def choices(data, key):
    values = data.get(key, [])
    if (not isinstance(values, list) or len(values) > 100
            or any(not isinstance(value, str) or len(value) > 180 for value in values)):
        raise ValueError(f"Invalid {key}.")
    return list(dict.fromkeys(values))


def task_name(value):
    if not TASK_NAME.fullmatch(value):
        raise ValueError("Invalid task name.")
    return value


def skills():
    catalog = skill_kit.merged(skill_kit.config())
    result = {}
    for name, entries in catalog.items():
        try:
            separator = skill_kit.body_of(name, entries[0]).split("---", 2)[1]
            match = re.search(r"^description:\s*(.+)$", separator, re.M)
            result[name] = match[1].strip().strip("\"'")[:600] if match else ""
        except (IndexError, ValueError, OSError, subprocess.SubprocessError):
            continue
    return result


def registry_info():
    return [{key: row[key] for key in ("id", "active", "roles", "local", "paid", "title") if key in row}
            for row in executors.describe()]


def queue_files():
    return {folder: sorted((ROOT / folder).glob("*.md")) for folder in ("pending", "done", "failed")}


def read_local(path, limit=65536, *, tail=True):
    """Read bounded regular files directly under runner-owned directories."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return ""
            truncated = tail and info.st_size > limit
            if truncated:
                stream.seek(info.st_size - limit)
            data = stream.read(limit).decode("utf-8", errors="replace")
            return data.split("\n", 1)[-1] if truncated else data
    except OSError:
        return ""


def statistics():
    cutoff = (date.today() - timedelta(days=STAT_DAYS - 1)).isoformat()
    historical = {}
    completed = Counter()
    structured = set()
    starts = {}
    durations = []
    limits = []
    active_limits = {}
    costs = {}
    # Historical runner.log remains readable. Structured events carry new outcomes,
    # exact timing and provider-reported costs without storing any prompt text.
    for line in read_local(ROOT / "logs/runner.log", 2 * 1024 * 1024).splitlines():
        stamp, separator, message = line[1:].partition("] ")
        day = stamp[:10]
        if not line.startswith("[") or not separator or day < cutoff:
            continue
        if message.startswith("AZ_EVENT "):
            try:
                event = json.loads(message.removeprefix("AZ_EVENT "))
                if not isinstance(event, dict):
                    continue
                kind = event["kind"]
                task = event.get("task")
                if kind == "completed":
                    completed[day, event["outcome"]] += 1
                    structured.add(task)
                elif kind == "attempt":
                    starts.pop(task, None)
                    durations.append({"task": task, "at": stamp, "agent": event["agent"],
                                      "seconds": event["seconds"]})
                elif kind == "limit":
                    item = {"agent": event["agent"], "at": stamp, "retry_at": event["retry_at"],
                            "scheduled_seconds": event["seconds"], "waited_seconds": None}
                    limits.append(item)
                    active_limits[event["agent"]] = item
                elif kind == "available" and (item := active_limits.pop(event["agent"], None)):
                    item["waited_seconds"] = round((datetime.fromisoformat(stamp)
                                                    - datetime.fromisoformat(item["at"])).total_seconds())
                elif kind == "cost":
                    key = (event["agent"], event["currency"])
                    amount = Decimal(event["amount"])
                    if amount.is_finite() and amount >= 0:
                        costs[key] = costs.get(key, Decimal(0)) + amount
            except (ValueError, TypeError, KeyError, ArithmeticError):
                continue
            continue
        match = re.fullmatch(r"(.+): ([a-z0-9-]+), attempt (\d+), .+", message)
        if match:
            starts[match[1]] = stamp
        name, _, outcome = message.partition(": DONE: ")
        if outcome:
            historical[name] = day
            if started := starts.pop(name, None):
                try:
                    duration = (datetime.fromisoformat(stamp) - datetime.fromisoformat(started)).total_seconds()
                    durations.append({"task": name, "at": stamp, "seconds": round(duration)})
                except ValueError:
                    pass
    # Legacy DONE lines precede the file move. New completion events follow it
    # and retain a failed outcome even if the task is retried and succeeds later.
    for name, day in historical.items():
        if name not in structured and (ROOT / "done" / f"{name}.md").is_file():
            completed[day, "done"] += 1
    totals = Counter()
    for item in durations:
        totals[item["task"]] += item["seconds"]
    return {"days": [{"day": day, "done": completed[day, "done"], "failed": completed[day, "failed"]}
                     for day in sorted({day for day, _ in completed}, reverse=True)],
            "durations": durations[-100:][::-1],
            "task_seconds": dict(totals.most_common(100)), "limits": limits[-100:][::-1],
            "costs": [{"agent": agent, "currency": currency, "amount": str(amount)}
                      for (agent, currency), amount in sorted(costs.items())],
            "paid_enabled": any(row["active"] and row["paid"] for row in registry_info())}


def details(data):
    snapshot = runner.snapshot()
    files = queue_files()
    states = snapshot["tasks"]
    pending = sorted(files["pending"], key=queue_state.sort_key(ROOT))
    rows = {}
    for folder, items in (("pending", pending), ("done", files["done"]), ("failed", files["failed"])):
        rows[folder] = []
        for path in items:
            entry = states.get(path.stem, {})
            row = {key: entry[key] for key in ("priority", "status", "executor", "attempt", "next_step")
                   if key in entry}
            config = pipelines.parse(read_local(path, 65536, tail=False))[1]
            requires = config.get("REQUIRES", "").split() if folder == "pending" else []
            rows[folder].append({"id": path.stem, "title": config.get("TITLE", ""),
                                 "requires": requires, **row})
    current = snapshot["current"]
    holds = {path.stem: reason for path in pending
             if (reason := read_local(ROOT / "state" / f"{path.stem}.hold", 4096))}
    log = ROOT / "logs/runner.log"
    attempt = Path((current.get("last") or current).get("log") or "runner.log")
    if data.get("attempt") is True and attempt.parent == log.parent and attempt.suffix == ".log":
        log = attempt
    tail = "\n".join(runner.ANSI.sub("", read_local(log)).splitlines()[-100:])
    return {"current": current, "active": snapshot["active"], "paused": snapshot["paused"],
            "agents": snapshot["agents"], "queue": rows, "holds": holds,
            "log": {"name": log.name, "text": tail}, "questions": queue_state.questions(ROOT)}


def dependencies(data, key="requires"):
    names = [task_name(value) for value in choices(data, key)]
    present = {item.stem for paths in queue_files().values() for item in paths}
    if any(name not in present for name in names):
        raise ValueError("A dependency is missing from this queue.")
    return names


def task_preview(data):
    ident = string(data, "id", 80, required=True)
    if not re.fullmatch(r"task-[a-z0-9-]{1,74}", ident):
        raise ValueError("Invalid task draft ID.")
    folder = string(data, "folder", required=True)
    if not Path(folder).expanduser().is_absolute():
        raise ValueError("Choose an absolute project folder.")
    repo = pipelines.repo_path(folder)
    if any(ord(char) < 32 for char in str(repo)):
        raise ValueError("Invalid project folder.")
    prompt = string(data, "prompt", 24000, required=True, multiline=True)
    goal = string(data, "goal", 6000, required=True, multiline=True)
    verify = string(data, "verify")
    permissions = string(data, "permissions") or "safe"
    if permissions not in PERMISSIONS:
        raise ValueError("Invalid permissions.")
    role = string(data, "executor_role") or "coding"
    if role not in executors.ROLES:
        raise ValueError("Invalid executor role.")
    selected = choices(data, "skills")
    # Confirm that all selected skills still exist. Only use their names in headers.
    if not set(selected) <= skill_kit.merged(skill_kit.config()).keys():
        raise ValueError("An Agent Kit skill is no longer available.")
    order = choices(data, "agents")
    registry = executors.load()
    if any(ident not in registry or not executors.enabled(ident, registry[ident])
           or executors.runnable(ident, registry[ident], role, explicit=True) for ident in order):
        raise ValueError("Select enabled executors compatible with the execution role.")
    formats = choices(data, "formats")
    if not set(formats) <= FORMAT_CHOICES.keys() or any(len(set(group) & set(formats)) > 1 for group in (
            ("brief", "detailed"), ("en", "ru", "lv"), ("report", "code", "plan"))):
        raise ValueError("Select one response length, language and type.")
    names = dependencies(data)
    output = f".az/results/{ident}.md"
    title = string(data, "title", 160)
    header = {"REPO": str(repo), "AGENT": "auto", "ROLE": role, "OUTPUT": output}
    if title:
        header["TITLE"] = title
    if verify:
        header["VERIFY"] = verify
    header["REMOTE"] = "local" if permissions == "safe" else permissions
    if selected:
        header["SKILL_NAMES"] = ",".join(selected)
    if names:
        header["REQUIRES"] = " ".join(names)
    if order:
        header["EXECUTOR"] = order[0]
        if order[1:]:
            header["FALLBACK"] = ",".join(order[1:])
        header["EXECUTOR_LIST_ONLY"] = "yes"
    instructions = [PERMISSIONS[permissions], *[FORMAT_CHOICES[key] for key in formats]]
    for key in ("role_rules", "format_rules"):
        if rule := string(data, key, 12000, multiline=True):
            instructions.append(rule)
    text = ("\n".join(f"{key}={value}" for key, value in header.items()) + "\n\n" + prompt
            + "\n\nAcceptance criteria:\n" + goal + "\n\n" + "\n".join(instructions) + "\n")
    return {"id": ident, "text": text, "digest": hashlib.sha256(text.encode()).hexdigest()}


def add_task(data):
    preview = task_preview(data)
    if preview["digest"] != data.get("digest"):
        raise ValueError("The task changed. Preview it again.")
    return write_task(ROOT, preview["id"], preview["text"])


def write_task(root, ident, text):
    path = root / "pending" / f"{ident}.md"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with handoff.task_lock(root, ident):
        # A retried HTTP request sees the original file in whichever queue owns it.
        for folder in ("pending", "done", "failed", "removed"):
            existing = root / folder / path.name
            if existing.exists():
                if existing.read_text(encoding="utf-8") == text:
                    return {"task": ident, "folder": folder}
                raise ValueError(f"{ident} already exists.")
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".", suffix=".tmp", mode="w",
                                         encoding="utf-8", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(text)
        try:
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return {"task": ident, "folder": "pending"}


def cli(command, *args):
    parsed = pipelines.build().parse_args([command, *args])
    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        result = getattr(pipelines, f"cmd_{command}")(parsed)
    if result:
        raise ValueError(output.getvalue().strip() or "Runner command failed.")
    return {"output": output.getvalue().strip()}


def queue_action(action, data):
    name = task_name(string(data, "task", required=True))
    hold = read_local(ROOT / "state" / f"{name}.hold", 4096)
    if action in ("queue-pause", "queue-resume") and hold.startswith("confirm:"):
        raise ValueError("Use the explicit approval or rejection controls for this task.")
    if action == "queue-priority":
        value = data.get("priority")
        if type(value) is not int or not 1 <= value <= 5:
            raise ValueError("Priority must be 1–5.")
        return cli("queue", "priority", name, str(value))
    if action == "queue-move":
        position = string(data, "position", required=True)
        if position not in ("first", "last", "before", "after"):
            raise ValueError("Invalid queue position.")
        args = [f"--{position}"]
        if position in ("before", "after"):
            anchor = task_name(string(data, "anchor", required=True))
            if anchor == name:
                raise ValueError("Choose another task.")
            args = [f"--{position}={anchor}"]
        return cli("queue", "move", name, *args)
    if action == "queue-dependencies":
        return cli("queue", "edit", name, "--set=REQUIRES=" + " ".join(dependencies(data)))
    if action == "handoff":
        return cli("handoff", name, "--to=" + string(data, "to", required=True),
                   "--reason=" + (string(data, "reason") or "requested from Runner"),
                   "--next=" + string(data, "next"))
    if action == "answer":
        if type(data.get("approve")) is not bool:
            raise ValueError("Choose whether to approve the requested step.")
        return cli("inbox", "answer", name, "yes" if data["approve"] else "no")
    return cli("queue", action.removeprefix("queue-"), name)


def plan_action(action, data):
    if action == "plan-confirm":
        ident = string(data, "id", 100, required=True)
        document = planner.load_plan(ROOT, ident)
        names = ([planner.task_name(document, task) for task in document["tasks"]]
                 if document["status"] == "queued" else planner.confirm(ROOT, ident))
        return {"tasks": names}
    prompt = string(data, "prompt", 24000, required=True, multiline=True)
    repo = pipelines.repo_path(string(data, "folder", required=True))
    if any(ord(char) < 32 for char in str(repo)):
        raise ValueError("Invalid project folder.")
    name = string(data, "scenario")
    if name:
        scenario, _ = scenarios.load(ROOT, name)
        draft = scenarios.to_plan(scenario, prompt)
    elif data.get("model") is True:
        order = [row["id"] for row in registry_info()
                 if row["active"] and not row["paid"] and not row["local"] and "analysis" in row["roles"]]
        if not order:
            raise ValueError("No enabled subscription executor can build the plan.")
        draft = planner.call_model(ROOT, prompt, order=order)
    else:
        draft = planner.split_list(prompt)
    document = planner.create(ROOT, draft, repo, prefix=f"p-{uuid4().hex[:12]}",
                              source=f"scenario:{name}" if name else "request", request=prompt)
    return {"id": document["id"], "title": document["plan"]["title"],
            "tasks": [{"task": planner.task_name(document, task), "text": planner.render_task(document, task)}
                      for task in document["tasks"]]}


def start():
    if runner.snapshot()["active"]:
        raise ValueError("This runner is already active.")
    script = ROOT / ".run-inner.sh"
    if not script.is_file():
        raise ValueError("The runner start script is missing.")
    suffix = ROOT.name.removeprefix("az-runner-")
    default = "az" if ROOT.name == "az-runner" else f"az-{suffix}" if suffix != ROOT.name else ROOT.name
    primary = Path(os.getenv("AZ_RUNNER_PRIMARY", ROOT)).resolve()
    session = os.getenv("AZ_TMUX_SESSION", default) if ROOT == primary else default
    probe = subprocess.run(["tmux", "has-session", "-t", f"={session}"], capture_output=True, timeout=5)
    if probe.returncode == 0:
        raise ValueError("The tmux session is already occupied.")
    env = [f"RUNNER_HOME={ROOT}", f"AZ_CENTER_ROOT={Path(__file__).resolve().parents[1]}"]
    env.extend(f"{key}={os.environ[key]}" for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME") if key in os.environ)
    options = ["--full"] if (ROOT / "state/full-rights").is_file() else []
    command = "exec " + shlex.join(["env", *env, "bash", str(script), *options])
    result = subprocess.run(["tmux", "new-session", "-d", "-s", session, "-c", str(ROOT), command],
                            capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Unable to start the runner.")
    return {}


def dispatch(action, data):
    if action == "details":
        return details(data)
    if action == "stats":
        return statistics()
    if action == "catalog":
        return {"skills": skills(), "executors": registry_info(), "roles": executors.ROLES,
                "scenarios": scenarios.listing(ROOT)}
    if action == "scenario-load":
        document, _ = scenarios.load(ROOT, string(data, "name", required=True))
        return {"scenario": document}
    if action == "scenario-save":
        name = string(data, "name", 32, required=True)
        if not scenarios.NAME.fullmatch(name) or not isinstance(data.get("scenario"), dict):
            raise ValueError("A scenario needs an ID and a stage list.")
        document = data["scenario"] | {"name": name}
        scenarios.save(ROOT, name, miniyaml.dumps(document))
        return {"name": name}
    if action == "task-preview":
        title = string(data, "title", 160)
        slug = planner.slug(title, 32) if title else ""
        prefix = f"task-{slug}-" if slug else "task-"
        return task_preview(data | {"id": prefix + uuid4().hex[:12]})
    if action == "task-add":
        return add_task(data)
    if action in ("plan-preview", "plan-confirm"):
        return plan_action(action, data)
    if action in ("queue-pause", "queue-resume", "queue-priority", "queue-move", "queue-dependencies",
                  "handoff", "answer"):
        return queue_action(action, data)
    if action == "start":
        return start()
    if action in ("pause", "resume", "stop", "retry"):
        return runner_command(action, string(data, "task") if action == "retry" else "")
    raise ValueError("Unknown Runner action.")


def runner_command(action, name=""):
    if action == "stop":
        from session import runner_owner, wait_stopped
        runner_owner(ROOT, interrupt=True)
        wait_stopped(ROOT)
        return {}
    argv = [action]
    if action == "retry":
        argv.append(f"--task={task_name(name)}")
    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        code = runner.main(argv)
    if code:
        raise ValueError(output.getvalue().strip() or "Runner action failed.")
    return {}


def main():
    os.umask(0o077)
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: az-agents runner-window ACTION (JSON on stdin)")
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError("Request is too large.")
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        if not (ROOT / "state").is_dir():
            raise ValueError("Select an available runner.")
        if ROOT not in runner_homes():
            raise ValueError("Select an available runner.")
        response = dispatch(sys.argv[1], data)
    except (ValueError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(response, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
