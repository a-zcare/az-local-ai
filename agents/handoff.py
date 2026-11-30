#!/usr/bin/env python3
"""Task handoff between executors: one executor per task, snapshot before switching.

The snapshot keeps DONE steps from the task ledger, changed files, ``git diff
--stat``, the latest check results and the next step. It is written to
``<repo>/.az/<task>.handoff.md`` and summarised in ``.az/HANDOFF.md`` and the
ledger, so the next executor continues from the same place.
"""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess

import queue_state

DEFAULT_RULES = "quota,failures:2,timeout"


class TaskBusy(RuntimeError):
    pass


def task_lock_path(root, name):
    key = hashlib.sha256(name.encode()).hexdigest()[:32]
    return Path(root) / "state" / f"task-{key}.lock"


@contextmanager
def task_lock(root, name):
    """Exclusive, non-blocking lock: held by the runner for a whole attempt."""
    target = task_lock_path(root, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TaskBusy(f"{name}: another executor is working on this task") from None
        yield lock


def parse_rules(text):
    """``quota,failures:2,timeout`` → {'quota': True, 'failures': 2, 'timeout': True}."""
    rules = {}
    for part in filter(None, (piece.strip() for piece in (text or "").split(","))):
        name, _, value = part.partition(":")
        if name not in ("quota", "failures", "timeout", "auth", "network", "verification"):
            raise ValueError(f"unknown handoff rule {name}")
        if name == "failures":
            if not value.isdecimal() or not 1 <= int(value) <= 20:
                raise ValueError("failures:N needs N between 1 and 20")
            rules[name] = int(value)
        elif value:
            raise ValueError(f"rule {name} takes no value")
        else:
            rules[name] = True
    return rules


def should_switch(rules, kind, executor_failures):
    if kind in ("quota", "timeout", "auth", "network", "verification") and rules.get(kind):
        return True
    return kind in ("execution", "verification") and bool(rules.get("failures")) and \
        executor_failures >= rules["failures"]


def _git(repo, *args):
    try:
        return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True,
                              timeout=30).stdout.rstrip()
    except (OSError, subprocess.SubprocessError):
        return ""


def snapshot(root, repo, name, source, target, reason, next_step=None):
    """Write the handoff snapshot and return its path."""
    repo = Path(repo)
    az = repo / ".az"
    az.mkdir(exist_ok=True)
    ledger = az / f"{name}.ledger.md"
    try:
        done = [line for line in ledger.read_text(encoding="utf-8").splitlines()
                if re.search(r"\bDONE\b", line)]
    except FileNotFoundError:
        done = []
    checks = []
    logs = Path(root) / "logs"
    for log in sorted(logs.glob(f"{name}.*verify.log"), key=lambda p: p.stat().st_mtime)[-3:]:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        checks.append(f"{log.name}: {lines[-1] if lines else '(empty)'}")
    entry = queue_state.get(root, name) or {}
    next_step = next_step or entry.get("next_step") or \
        "Read the ledger, compare it with git status and continue the first step without a DONE entry."
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    status = _git(repo, "status", "--short")
    body = [
        f"# Handoff {name}", "",
        f"- Time: {stamp}",
        f"- From: {source or 'none'} → To: {target or 'next available executor'}",
        f"- Reason: {reason}",
        f"- Branch: {_git(repo, 'branch', '--show-current')} HEAD {_git(repo, 'rev-parse', '--short', 'HEAD')}",
        f"- Attempt: {entry.get('attempt', 0)}", "",
        "## DONE steps (ledger)", *(done or ["(none recorded)"]), "",
        "## Changed files (git status --short)", "```", status or "(clean)", "```", "",
        "## git diff --stat", "```", _git(repo, "diff", "--stat") or "(no unstaged changes)", "```", "",
        "## Check results", *(checks or ["(no checks run yet)"]), "",
        "## Next step", next_step, "",
    ]
    target_path = az / f"{name}.handoff.md"
    temp = target_path.with_name(f".{target_path.name}.{os.getpid()}")
    temp.write_text("\n".join(body), encoding="utf-8")
    temp.replace(target_path)
    summary = f"HANDOFF: {source or 'none'} -> {target or 'auto'}; {reason}; snapshot {target_path}"
    with ledger.open("a", encoding="utf-8") as stream:
        print(summary, file=stream)
    with (az / "HANDOFF.md").open("a", encoding="utf-8") as stream:
        print(f"- {name}: {summary}", file=stream)
        print(f"  next: {next_step}", file=stream)
    return target_path


def assign(root, name, target):
    """Persist the executor override that the runner reads before each attempt."""
    state = Path(root) / "state"
    override = state / f"{name}.executor"
    state.mkdir(parents=True, exist_ok=True)
    if target:
        temp = override.with_name(f".{override.name}.{os.getpid()}")
        temp.write_text(target, encoding="utf-8")
        temp.replace(override)
        for leftover in (f"{name}.{target}.retry", f"{name}.{target}.failures"):
            (state / leftover).unlink(missing_ok=True)
    else:
        override.unlink(missing_ok=True)


def forced(root, name):
    try:
        value = (Path(root) / "state" / f"{name}.executor").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return value or None


def manual(root, name, target, reason="manual handoff", next_step=None, repo=None):
    """``az-agents handoff TASK --to EXECUTOR``: refuses while the task is running."""
    with task_lock(root, name):
        entry = queue_state.get(root, name) or {}
        source = forced(root, name) or entry.get("executor")
        if repo is not None:
            path = snapshot(root, repo, name, source, target, reason, next_step)
        else:
            path = None
        assign(root, name, target)
        queue_state.record(root, name, executor=target, previous_executor=source,
                           next_step=next_step or f"continue with {target} from handoff snapshot",
                           handoff=str(path) if path else None)
        return path
