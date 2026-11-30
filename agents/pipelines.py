#!/usr/bin/env python3
"""az-agents plan | queue | handoff | scenario | executors | inbox.

Queue planning and editing for the AZ runner. Everything works on
``RUNNER_HOME`` (default ``~/az-runner``) and keeps the existing
``pending/*.md`` format, so older queues and tools keep working.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

import executors  # noqa: E402
import handoff  # noqa: E402
import miniyaml  # noqa: E402
import planner  # noqa: E402
import queue_state  # noqa: E402
import scenarios  # noqa: E402

ROOT = Path(os.getenv("RUNNER_HOME", Path.home() / "az-runner")).expanduser().resolve()
EDITABLE = ("AGENT", "EXECUTOR", "ROLE", "FALLBACK", "HANDOFF_ON", "TIMEOUT_MIN", "CONFIRM",
            "VERIFY", "OUTPUT", "REQUIRES", "LOCAL_OK", "CRITICAL", "ALLOW_WEAK")


def fail(message, code=1):
    print(f"az-agents: {message}", file=sys.stderr)
    return code


def ensure_dirs():
    for folder in ("pending", "done", "failed", "state", "logs"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)


def task_file(name):
    if not name or Path(name).name != name or name.startswith("."):
        raise ValueError("invalid task name")
    path = ROOT / "pending" / f"{name}.md"
    if not path.is_file():
        raise ValueError(f"{name} is not pending")
    return path


def parse(text):
    header, _, body = text.partition("\n\n")
    config = dict(line.split("=", 1) for line in header.splitlines() if "=" in line)
    return header, config, body


def check_task_text(text):
    _, config, body = parse(text)
    if not config.get("REPO") or not body.strip():
        raise ValueError("task needs REPO and a prompt after a blank line")
    if not (config.get("OUTPUT") or config.get("VERIFY")):
        raise ValueError("task needs OUTPUT or VERIFY")
    if config.get("ROLE") and config["ROLE"] not in executors.ROLES:
        raise ValueError(f"ROLE must be one of {', '.join(executors.ROLES)}")
    registry = executors.load()
    if config.get("EXECUTOR", "auto") not in ("auto", *registry):
        raise ValueError(f"unknown EXECUTOR {config['EXECUTOR']}")
    handoff.parse_rules(config.get("HANDOFF_ON", ""))
    timeout = config.get("TIMEOUT_MIN", "")
    if timeout and (not timeout.isdecimal() or not 1 <= int(timeout) <= 1440):
        raise ValueError("TIMEOUT_MIN must be 1..1440")
    return config


def queue_cycle(replacement=None):
    """Reject REQUIRES cycles across pending tasks (with an optional edited task)."""
    graph = {}
    for path in (ROOT / "pending").glob("*.md"):
        text = replacement[1] if replacement and replacement[0] == path.stem else path.read_text(encoding="utf-8")
        graph[path.stem] = [item for item in parse(text)[1].get("REQUIRES", "").split()]
    graph = {name: [dep for dep in deps if dep in graph] for name, deps in graph.items()}
    return planner._cycle(graph)


def confirm_interactively(document, assume_yes):
    print(planner.summary(document))
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print(f"\nЧерновик сохранён. Подтвердите: az-agents plan confirm {document['id']}")
        return False
    answer = input("\nПоставить в очередь? [y/N] ").strip().lower()
    return answer in ("y", "yes", "д", "да")


def read_request(args):
    if bool(args.text) == bool(args.file):
        raise ValueError("give exactly one of --text or --file")
    if args.file:
        return Path(args.file).expanduser().read_text(encoding="utf-8")
    return args.text


def repo_path(value):
    repo = Path(value or os.getcwd()).expanduser().resolve()
    inside = subprocess.run(["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
                            capture_output=True, text=True)
    if inside.stdout.strip() != "true":
        raise ValueError(f"{repo} is not a Git worktree")
    return repo


def cmd_plan(args):
    ensure_dirs()
    if args.action == "list":
        for path in sorted(planner.plans_dir(ROOT).glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            print(f"{data['id']}\t{data['status']}\t{len(data['tasks'])} tasks\t{data['plan'].get('title', '')}")
        return 0
    if args.action == "show":
        document = planner.load_plan(ROOT, args.id)
        print(json.dumps(document, ensure_ascii=False, indent=2) if args.json else planner.summary(document))
        return 0
    if args.action == "confirm":
        names = planner.confirm(ROOT, args.id)
        print("\n".join(f"pending/{name}.md" for name in names))
        return 0
    if args.action == "discard":
        document = planner.load_plan(ROOT, args.id)
        if document["status"] != "draft":
            return fail(f"plan {args.id} is {document['status']}")
        document["status"] = "discarded"
        path = planner.plans_dir(ROOT) / f"{args.id}.json"
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    request = read_request(args)
    repo = repo_path(args.repo)
    if args.no_model:
        draft = planner.split_list(request)
    else:
        log = ROOT / "logs" / "planner.log"
        draft = planner.call_model(ROOT, request, attempts_log=log)
    document = planner.create(ROOT, draft, repo, prefix=args.prefix, allow_weak=args.allow_weak,
                              request=request)
    if confirm_interactively(document, args.yes):
        names = planner.confirm(ROOT, document["id"])
        print(f"\nВ очереди: {len(names)} задач(и).")
    return 0


def cmd_queue(args):
    ensure_dirs()
    action = args.action
    if action == "list":
        data = queue_state.sync(ROOT)
        pending = sorted((ROOT / "pending").glob("*.md"), key=queue_state.sort_key(ROOT))
        rows = []
        for folder, items in (("pending", pending), ("done", sorted((ROOT / "done").glob("*.md"))),
                              ("failed", sorted((ROOT / "failed").glob("*.md")))):
            for item in items:
                entry = data["tasks"].get(item.stem, {})
                rows.append({"task": item.stem, "folder": folder, "status": entry.get("status", folder),
                             "priority": entry.get("priority", queue_state.DEFAULT_PRIORITY),
                             "executor": handoff.forced(ROOT, item.stem) or entry.get("executor", "auto"),
                             "attempt": entry.get("attempt", 0), "next_step": entry.get("next_step", "")})
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for row in rows:
                print(f"{row['folder']:<7} P{row['priority']} {row['status']:<8} {row['task']:<40} "
                      f"{row['executor']:<9} #{row['attempt']} {row['next_step']}")
        return 0
    name = args.task
    if action == "show":
        path = task_file(name) if (ROOT / "pending" / f"{name}.md").exists() else None
        for folder in ("done", "failed"):
            if path is None and (ROOT / folder / f"{name}.md").is_file():
                path = ROOT / folder / f"{name}.md"
        if path is None:
            return fail(f"{name} not found")
        print(path.read_text(encoding="utf-8"))
        print("--- state ---")
        print(json.dumps(queue_state.get(ROOT, name) or {}, ensure_ascii=False, indent=2))
        return 0
    path = task_file(name)
    if action == "priority":
        if not 1 <= args.value <= 5:
            return fail("priority must be 1..5")
        queue_state.record(ROOT, name, priority=args.value)
        return 0
    if action == "move":
        queue_state.sync(ROOT)
        position = 0 if args.first else None
        order = queue_state.move(ROOT, name, before=args.before, after=args.after, position=position)
        print("\n".join(order))
        return 0
    if action == "pause":
        (ROOT / "state" / f"{name}.hold").write_text("paused by user", encoding="utf-8")
        queue_state.record(ROOT, name, status="paused", next_step="paused by user; az-agents queue resume")
        try:
            with handoff.task_lock(ROOT, name):
                pass
        except handoff.TaskBusy:
            print("Задача сейчас выполняется: пауза начнёт действовать после текущей попытки.")
        return 0
    if action == "resume":
        hold = ROOT / "state" / f"{name}.hold"
        reason = hold.read_text(encoding="utf-8") if hold.exists() else ""
        if reason.startswith("confirm:"):
            queue_state.answer(ROOT, name, True)
        elif reason.startswith("rejected:"):
            # A rejected question is asked again on the next attempt.
            hold.unlink()
            item = queue_state.inbox_dir(ROOT) / f"{name}.json"
            if item.exists():
                item.replace(item.with_name(f"{name}.{int(os.path.getmtime(item))}.closed"))
            queue_state.record(ROOT, name, status="pending", next_step="resumed; question will be asked again")
        else:
            hold.unlink(missing_ok=True)
            queue_state.record(ROOT, name, status="pending", next_step="resumed")
        return 0
    with handoff.task_lock(ROOT, name):
        if action == "remove":
            dependents = [item.stem for item in (ROOT / "pending").glob("*.md")
                          if name in parse(item.read_text(encoding="utf-8"))[1].get("REQUIRES", "").split()]
            if dependents and not args.force:
                return fail(f"{', '.join(sorted(dependents))} depend on {name}; use --force")
            removed = ROOT / "removed"
            removed.mkdir(exist_ok=True)
            target = removed / path.name
            if target.exists():
                target = removed / f"{path.stem}.{int(os.path.getmtime(path))}.md"
            path.replace(target)
            queue_state.record(ROOT, name, status="removed", next_step=f"moved to {target}")
            queue_state.sync(ROOT)
            print(target)
            return 0
        if action == "edit":
            text = path.read_text(encoding="utf-8")
            if args.set:
                header, _, body = text.partition("\n\n")
                lines = header.splitlines()
                for item in args.set:
                    key, sep, value = item.partition("=")
                    if not sep or key not in EDITABLE:
                        return fail(f"--set KEY=VALUE with KEY in {', '.join(EDITABLE)}")
                    lines = [line for line in lines if not line.startswith(f"{key}=")]
                    if value:
                        lines.append(f"{key}={value}")
                new = "\n".join(lines) + "\n\n" + body
            else:
                editor = os.getenv("VISUAL") or os.getenv("EDITOR") or "nano"
                with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False, encoding="utf-8") as temp:
                    temp.write(text)
                try:
                    if subprocess.run([*editor.split(), temp.name]).returncode:
                        return fail("editor exited with an error; task unchanged")
                    new = Path(temp.name).read_text(encoding="utf-8")
                finally:
                    os.unlink(temp.name)
            check_task_text(new)
            cycle = queue_cycle((name, new))
            if cycle:
                return fail("REQUIRES cycle: " + " -> ".join(cycle))
            temp_path = path.with_name(f".{path.name}.{os.getpid()}")
            temp_path.write_text(new, encoding="utf-8")
            temp_path.replace(path)
            print(f"updated {path}")
            return 0
    return fail(f"unknown action {action}")


def cmd_handoff(args):
    ensure_dirs()
    registry = executors.load()
    if args.to not in registry:
        return fail(f"unknown executor {args.to}; see az-agents executors list")
    if not executors.enabled(args.to, registry[args.to]):
        return fail(f"{args.to} is disabled or not configured")
    path = None
    for folder in ("pending", "failed"):
        candidate = ROOT / folder / f"{args.task}.md"
        if Path(args.task).name == args.task and candidate.is_file():
            path = candidate
    if path is None:
        return fail(f"{args.task} is not pending or failed")
    config = parse(path.read_text(encoding="utf-8"))[1]
    role = config.get("ROLE")
    entry = registry[args.to]
    problem = executors.runnable(args.to, entry, role, critical=config.get("CRITICAL") == "yes",
                                 allow_weak=config.get("ALLOW_WEAK") == "yes" or args.allow_weak,
                                 explicit=True)
    if problem:
        return fail(problem)
    repo = Path(config.get("REPO", "")).expanduser()
    try:
        snapshot = handoff.manual(ROOT, args.task, args.to, reason=f"manual: {args.reason}",
                                  next_step=args.next, repo=repo if (repo / ".git").exists() else None)
    except handoff.TaskBusy as error:
        return fail(f"{error}; stop the current attempt first (one executor per task)")
    print(f"{args.task}: next executor {args.to}" + (f"; snapshot {snapshot}" if snapshot else ""))
    if path.parent.name == "failed":
        print(f"Задача в failed/: верните её командой az-agents runner retry {args.task}")
    return 0


def cmd_scenario(args):
    ensure_dirs()
    if args.action == "list":
        for item in scenarios.listing(ROOT):
            stages = " → ".join(item.get("stages", [])) or item.get("error", "")
            print(f"{item['name']:<12} {item['origin']:<8} {item.get('title', ''):<24} {stages}")
        return 0
    if args.action == "show":
        data, path = scenarios.load(ROOT, args.name)
        print(f"# {path}")
        print(miniyaml.dumps(data), end="")
        return 0
    if args.action == "save":
        if bool(args.file) == bool(args.source):
            return fail("give exactly one of --file or --from")
        if args.file:
            text = Path(args.file).expanduser().read_text(encoding="utf-8")
        else:
            data, _ = scenarios.load(ROOT, args.source)
            text = miniyaml.dumps({**data, "name": args.name})
        print(scenarios.save(ROOT, args.name, text))
        return 0
    data, _ = scenarios.load(ROOT, args.name)
    request = read_request(args)
    repo = repo_path(args.repo)
    document = planner.create(ROOT, scenarios.to_plan(data, request), repo,
                              prefix=args.prefix or f"{data['name']}-{planner.slug(request, 16)}",
                              allow_weak=args.allow_weak, source=f"scenario:{data['name']}", request=request)
    if confirm_interactively(document, args.yes):
        names = planner.confirm(ROOT, document["id"])
        print(f"\nВ очереди: {len(names)} этап(а/ов).")
    return 0


def cmd_executors(args):
    if args.action == "list":
        rows = executors.describe()
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        for row in rows:
            flags = [flag for flag in ("local", "paid") if row.get(flag)]
            print(f"{row['priority']:>2} {row['id']:<10} {'on ' if row['active'] else 'off'} "
                  f"{row['backend']:<8} {','.join(row['roles']):<36} {' '.join(flags)}")
        return 0
    changes = {}
    for item in args.values:
        key, sep, value = item.partition("=")
        if not sep or key not in ("enabled", "priority", "roles", "model", "argv", "backend", "title"):
            return fail("use key=value with key in enabled, priority, roles, model, argv, backend, title")
        if key == "enabled":
            if value not in ("true", "false"):
                return fail("enabled=true|false")
            changes[key] = value == "true"
        elif key == "priority":
            changes[key] = int(value)
        elif key == "roles":
            changes[key] = [part for part in value.split(",") if part]
        elif key == "argv":
            changes[key] = json.loads(value) if value.startswith("[") else value.split()
        else:
            changes[key] = value
    entry = executors.save_override(args.id, changes)
    print(json.dumps({args.id: entry}, ensure_ascii=False, indent=2))
    if entry.get("paid") and entry.get("enabled"):
        print("Платный исполнитель: проверьте доступность ключа и модели командой az-agents agents status.")
    return 0


def cmd_inbox(args):
    ensure_dirs()
    if args.action == "list":
        items = queue_state.questions(ROOT, include_closed=args.all)
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
        for item in items if not args.json else []:
            print(f"{item['task']:<40} {item['status']:<8} {item['question']}")
        return 0
    queue_state.answer(ROOT, args.task, args.answer in ("yes", "y", "да"))
    return 0


def build():
    parser = argparse.ArgumentParser(prog="az-agents", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="request or list → confirmed queue")
    plan.add_argument("action", nargs="?", default="new", choices=("new", "list", "show", "confirm", "discard"))
    plan.add_argument("id", nargs="?")
    plan.add_argument("--text")
    plan.add_argument("--file")
    plan.add_argument("--repo")
    plan.add_argument("--prefix")
    plan.add_argument("--no-model", action="store_true", help="one task per list line, no model call")
    plan.add_argument("--allow-weak", action="store_true", help="allow critical tasks on local models")
    plan.add_argument("--yes", action="store_true", help="queue without asking")
    plan.add_argument("--json", action="store_true")

    queue = sub.add_parser("queue", help="list and edit the queue")
    queue.add_argument("action", choices=("list", "show", "edit", "move", "priority", "remove", "pause", "resume"))
    queue.add_argument("task", nargs="?")
    queue.add_argument("value", nargs="?", type=int)
    queue.add_argument("--before")
    queue.add_argument("--after")
    queue.add_argument("--first", action="store_true")
    queue.add_argument("--last", action="store_true")
    queue.add_argument("--set", action="append")
    queue.add_argument("--force", action="store_true")
    queue.add_argument("--json", action="store_true")

    hand = sub.add_parser("handoff", help="hand a task to another executor")
    hand.add_argument("task")
    hand.add_argument("--to", required=True)
    hand.add_argument("--reason", default="requested by user")
    hand.add_argument("--next", help="next step for the new executor")
    hand.add_argument("--allow-weak", action="store_true")

    scen = sub.add_parser("scenario", help="saved stage pipelines")
    scen.add_argument("action", choices=("list", "show", "run", "save"))
    scen.add_argument("name", nargs="?")
    scen.add_argument("--text")
    scen.add_argument("--file")
    scen.add_argument("--from", dest="source")
    scen.add_argument("--repo")
    scen.add_argument("--prefix")
    scen.add_argument("--allow-weak", action="store_true")
    scen.add_argument("--yes", action="store_true")

    ex = sub.add_parser("executors", help="model registry: roles, priority, switch order")
    ex.add_argument("action", choices=("list", "set"))
    ex.add_argument("id", nargs="?")
    ex.add_argument("values", nargs="*")
    ex.add_argument("--json", action="store_true")

    inbox = sub.add_parser("inbox", help="questions waiting for the user")
    inbox.add_argument("action", choices=("list", "answer"))
    inbox.add_argument("task", nargs="?")
    inbox.add_argument("answer", nargs="?", choices=("yes", "no", "y", "n", "да", "нет"))
    inbox.add_argument("--all", action="store_true")
    inbox.add_argument("--json", action="store_true")
    return parser


def main(argv=None):
    parser = build()
    args = parser.parse_args(argv)
    os.umask(0o077)
    needs = {"queue": lambda a: a.action != "list" and not a.task,
             "plan": lambda a: a.action in ("show", "confirm", "discard") and not a.id,
             "scenario": lambda a: a.action != "list" and not a.name,
             "executors": lambda a: a.action == "set" and (not a.id or not a.values),
             "inbox": lambda a: a.action == "answer" and not (a.task and a.answer)}
    if needs.get(args.command, lambda a: False)(args):
        parser.error("missing argument for this action")
    if args.command == "queue" and args.action == "priority" and args.value is None:
        parser.error("queue priority TASK 1..5")
    handlers = {"plan": cmd_plan, "queue": cmd_queue, "handoff": cmd_handoff,
                "scenario": cmd_scenario, "executors": cmd_executors, "inbox": cmd_inbox}
    try:
        return handlers[args.command](args)
    except (ValueError, OSError, handoff.TaskBusy) as error:
        return fail(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
