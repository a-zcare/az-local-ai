"""Persistent one-shot and cron entries consumed by the existing runner."""
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
import fcntl
import itertools
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

UTC = timezone.utc


def atomic_text(path, text, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
        temp = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def change(root, operation):
    path = root / "state/schedule.json"
    with locked(path.with_suffix(".lock")):
        entries = load(root)
        before = json.dumps(entries)
        result = operation(entries)
        after = json.dumps(entries)
        if after != before:
            atomic_text(path, after + "\n")
        return result


def load(root):
    try:
        return json.loads((root / "state/schedule.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def values(field, low, high):
    result = set()
    for part in field.split(","):
        span, slash, step = part.partition("/")
        if not slash:
            step = "1"
        if not step.isascii() or not step.isdecimal() or not 1 <= int(step) <= high - low + 1:
            raise ValueError("Invalid cron step.")
        if span == "*":
            first, last = low, high
        else:
            first, sep, last = span.partition("-")
            last = last if sep else str(high) if slash else first
            if not all(value.isascii() and value.isdecimal() for value in (first, last)):
                raise ValueError("Cron uses numeric fields.")
            first, last = int(first), int(last)
            if not low <= first <= last <= high:
                raise ValueError("Cron field is out of range.")
        result.update(range(first, last + 1, int(step)))
    return result


def cron_next(expression, after):
    fields = expression.split()
    ranges = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
    if len(fields) != len(ranges):
        raise ValueError("Cron requires five fields.")
    minutes, hours, days, months, weekdays = (values(field, *bounds) for field, bounds in zip(fields, ranges))
    if 7 in weekdays:
        weekdays.add(0)
    after = after.astimezone(UTC)
    day = after.date()
    # A day-by-day search bounds work even for impossible dates or leap days.
    for _ in range(366 * 9):
        if day.month in months:
            dom, dow = day.day in days, (day.weekday() + 1) % 7 in weekdays
            matches = dom and dow if fields[2].startswith("*") or fields[4].startswith("*") else dom or dow
            if matches:
                for hour, minute in itertools.product(sorted(hours), sorted(minutes)):
                    instant = datetime.combine(day, time(hour, minute), UTC)
                    if instant > after:
                        return instant
        if day == date.max:
            break
        day += timedelta(days=1)
    raise ValueError("Cron has no upcoming occurrence.")


def add(root, draft, spec, now=None):
    from runner_window import task_preview

    now = now or datetime.now(UTC)
    ident = uuid4().hex[:12]
    # Validate the same task payload used by the Runner at creation time.
    preview = task_preview(draft | {"id": f"task-{ident}"})
    if "at" in spec:
        try:
            instant = datetime.fromisoformat(spec["at"])
            if instant.tzinfo is None:
                raise ValueError
            instant = instant.astimezone(UTC)
        except (ValueError, OverflowError):
            raise ValueError("Use an ISO 8601 date and time with UTC offset.") from None
        if instant <= now:
            raise ValueError("Choose a future time.")
    else:
        instant = cron_next(spec["cron"], now)
    row = dict(spec, id=ident, next_at=instant.isoformat(), status="scheduled", title=draft.get("title") or "",
               text=preview["text"])
    change(root, lambda entries: entries.update({ident: row}))
    return public(row)


def public(row):
    return {key: row[key] for key in ("id", "title", "at", "cron", "next_at", "status", "last_task") if key in row}


def remove(root, ident):
    return {"removed": change(root, lambda entries: entries.pop(ident, None)) is not None}


def task_document(row, name):
    header, _, body = row["text"].partition("\n\n")
    lines = [f"OUTPUT=.az/results/{name}.md" if line.startswith("OUTPUT=") else line for line in header.splitlines()]
    return "\n".join(lines) + "\n\n" + body


def release_due(root, now=None):
    from handoff import TaskBusy
    from runner_window import write_task

    now = now or datetime.now(UTC)
    if not (root / "state/schedule.json").is_file():
        return []

    def claim(entries):
        queued = []
        for row in entries.values():
            if row["status"] != "scheduled":
                continue
            instant = datetime.fromisoformat(row["next_at"])
            if instant > now:
                continue
            name = f"task-{row['id']}-{int(instant.timestamp())}"
            try:
                write_task(root, name, task_document(row, name))
            except TaskBusy:
                continue
            row["last_task"] = name
            if "cron" in row:
                row["next_at"] = cron_next(row["cron"], now).isoformat()
            else:
                row.update(status="queued", next_at=None)
            queued.append(name)
        return queued

    return change(root, claim)
