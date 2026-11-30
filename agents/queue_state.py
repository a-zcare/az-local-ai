#!/usr/bin/env python3
"""``state/queue-state.json``: per-task status, executor, attempt and next step.

Writers (the runner and ``az-agents queue``) serialise through an flock on
``state/queue-state.lock`` and replace the file atomically, so a reader never
sees a partial document and two writers never lose each other's update.
"""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import time

STATUSES = ("pending", "running", "waiting", "paused", "blocked", "done", "failed", "removed")
DEFAULT_PRIORITY = 3


def path(root):
    return Path(root) / "state" / "queue-state.json"


def empty():
    return {"version": 1, "updated_at": None, "order": [], "tasks": {}}


def load(root):
    try:
        data = json.loads(path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty()
    except ValueError:
        # A damaged file must not stop the queue; keep a copy for inspection.
        damaged = path(root).with_suffix(f".damaged-{int(time.time())}")
        path(root).replace(damaged)
        return empty()
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), dict):
        return empty()
    data.setdefault("order", [])
    return data


def _write(root, data):
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = iso(time.time())
    temp = target.with_name(f".{target.name}.{os.getpid()}")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)


@contextmanager
def transaction(root):
    lock_path = Path(root) / "state" / "queue-state.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load(root)
        yield data
        _write(root, data)


def iso(timestamp):
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds") if timestamp else None


def record(root, name, **fields):
    """Merge ``fields`` into the task entry; ``status`` must be a known value."""
    status = fields.get("status")
    if status is not None and status not in STATUSES:
        raise ValueError(f"unknown status {status}")
    with transaction(root) as data:
        entry = data["tasks"].setdefault(name, {"status": "pending", "priority": DEFAULT_PRIORITY})
        entry.update({key: value for key, value in fields.items()})
        entry["updated_at"] = iso(time.time())
        if name not in data["order"] and status not in ("done", "failed", "removed"):
            data["order"].append(name)
        return dict(entry)


def get(root, name):
    return load(root)["tasks"].get(name)


def sort_key(root):
    """Key for pending files: priority (1 = first), explicit order, then name.

    Queues without a state file sort by name, exactly as before.
    """
    data = load(root)
    order = {name: index for index, name in enumerate(data["order"])}
    tasks = data["tasks"]

    def key(item):
        name = item.stem
        entry = tasks.get(name, {})
        return (int(entry.get("priority", DEFAULT_PRIORITY)), order.get(name, len(order)), name)
    return key


def sync(root):
    """Reconcile entries with the files in pending/done/failed (cheap, idempotent)."""
    root = Path(root)
    with transaction(root) as data:
        for folder, status in (("done", "done"), ("failed", "failed")):
            for item in (root / folder).glob("*.md"):
                entry = data["tasks"].setdefault(item.stem, {"priority": DEFAULT_PRIORITY})
                if entry.get("status") != status:
                    entry.update(status=status, updated_at=iso(time.time()),
                                 next_step="—" if status == "done" else f"az-agents runner retry {item.stem}")
        for item in (root / "pending").glob("*.md"):
            entry = data["tasks"].setdefault(item.stem, {"status": "pending", "priority": DEFAULT_PRIORITY})
            if entry.get("status") in ("done", "failed", "removed"):
                entry.update(status="pending", updated_at=iso(time.time()))
            if item.stem not in data["order"]:
                data["order"].append(item.stem)
        live = {item.stem for item in (root / "pending").glob("*.md")}
        data["order"] = [name for name in data["order"] if name in live]
        return data


def move(root, name, before=None, after=None, position=None):
    with transaction(root) as data:
        order = data["order"]
        if name not in order:
            raise ValueError(f"{name} is not in the pending order")
        order.remove(name)
        if before or after:
            anchor = before or after
            if anchor not in order:
                order.append(name)
                raise ValueError(f"{anchor} is not in the pending order")
            order.insert(order.index(anchor) + (1 if after else 0), name)
        else:
            index = max(0, min(len(order), position if position is not None else len(order)))
            order.insert(index, name)
        return list(order)


def inbox_dir(root):
    path = Path(root) / "inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ask(root, name, question):
    """Hold a task with a question for the user ("incoming decisions")."""
    root = Path(root)
    hold = root / "state" / f"{name}.hold"
    item = inbox_dir(root) / f"{name}.json"
    if not item.exists():
        temp = item.with_name(f".{item.name}.{os.getpid()}")
        temp.write_text(json.dumps({"id": name, "task": name, "kind": "confirm", "question": question,
                                    "status": "open", "created_at": iso(time.time())},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(item)
    temp = hold.with_name(f".{hold.name}.{os.getpid()}")
    temp.write_text(f"confirm: {question}", encoding="utf-8")
    temp.replace(hold)
    record(root, name, status="blocked", next_step=f"confirm: {question}")


def answer(root, name, approve):
    root = Path(root)
    item = inbox_dir(root) / f"{name}.json"
    hold = root / "state" / f"{name}.hold"
    try:
        data = json.loads(item.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"no open question for {name}") from None
    if data.get("status") != "open":
        raise ValueError(f"question for {name} is already {data.get('status')}")
    data.update(status="approved" if approve else "rejected", answered_at=iso(time.time()))
    temp = item.with_name(f".{item.name}.{os.getpid()}")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(item)
    if approve:
        (root / "state" / f"{name}.confirmed").write_text(data.get("question", ""), encoding="utf-8")
        hold.unlink(missing_ok=True)
        record(root, name, status="pending", next_step="confirmed; ready")
    else:
        hold.write_text(f"rejected: {data.get('question', '')}", encoding="utf-8")
        record(root, name, status="blocked",
               next_step="rejected by user; edit or remove the task, or resume it")
    return data


def questions(root, include_closed=False):
    items = []
    for path in sorted((Path(root) / "inbox").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if include_closed or data.get("status") == "open":
            items.append(data)
    return items
