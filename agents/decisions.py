"""Task-linked incoming decisions in a project's existing DECISIONS.md."""
import hashlib
import os
from pathlib import Path
import re
import stat

from schedule import atomic_text, locked

HEADING = re.compile(r"^#{1,6}[ \t]+(D-[0-9]{3,})\b.*$", re.M)
BOUNDARY = re.compile(r"^#{1,6}[ \t]+\S", re.M)
FIELDS = re.compile(r"^- (Task|Задача|Question|Вопрос|Option|Вариант|Recommendation|Рекомендация|Answer|Ответ):[ \t]*(\S.*)$", re.M)
KEYS = dict(zip(("Task", "Question", "Option", "Recommendation", "Answer", "Задача", "Вопрос",
                 "Вариант", "Рекомендация", "Ответ"),
                ("task", "question", "option", "recommendation", "answer",
                 "task", "question", "option", "recommendation", "answer")))


def document(repo):
    path = repo / "DECISIONS.md"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return path, "", 0o600
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if stat.S_ISREG(info.st_mode) and info.st_size <= 2 * 1024 * 1024:
            return path, stream.read(2 * 1024 * 1024).decode("utf-8", errors="replace"), stat.S_IMODE(info.st_mode)
    return path, "", 0o600


def items(text, task):
    for heading in HEADING.finditer(text):
        following = BOUNDARY.search(text, heading.end())
        end = following.start() if following else len(text)
        block = text[heading.start():end]
        row = {"id": heading[1], "options": [], "revision": hashlib.sha256(block.rstrip().encode()).hexdigest()[:24]}
        for match in FIELDS.finditer(block):
            key, value = KEYS[match[1]], match[2].strip()
            if key == "option":
                row["options"].append(value)
            else:
                row[key] = value
        if row.get("task") == task and row.get("question") and row["options"]:
            yield row, end


def pending(root):
    from runner_window import read_local

    for path in sorted((root / "pending").glob("*.md")):
        header = read_local(path, tail=False).partition("\n\n")[0]
        repo = next((line[5:] for line in header.splitlines() if line.startswith("REPO=")), "")
        if repo:
            yield path.stem, Path(repo).expanduser().resolve()


def open_items(root):
    documents = {}
    for task, repo in pending(root):
        if repo not in documents:
            _, documents[repo], _ = document(repo)
        for row, _ in items(documents[repo], task):
            if "answer" not in row:
                yield row


def blocking(repo, task, held=""):
    _, text, _ = document(repo)
    rows = [row for row, _ in items(text, task)]
    # An unrecognized manual hold must survive format errors or file removal.
    if held and not any(row["id"] == held for row in rows):
        return held
    return next((row["id"] for row in rows if "answer" not in row), None)


def answer(root, task, ident, revision, option):
    import handoff
    import queue_state

    with handoff.task_lock(root, task):
        repo = dict(pending(root)).get(task)
        if repo is None:
            raise ValueError("Task is not pending.")
        key = hashlib.sha256(os.fsencode(repo)).hexdigest()
        state = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
        with locked(state / f"az-agents/decisions/{key}.lock"):
            path, text, mode = document(repo)
            found = [(row, end) for row, end in items(text, task) if row["id"] == ident]
            if len(found) != 1:
                raise ValueError("Decision is missing or ambiguous.")
            row, end = found[0]
            if row.get("answer") != str(option):
                if "answer" in row or row["revision"] != revision or not 1 <= option <= len(row["options"]):
                    raise ValueError("Decision changed or option is invalid. Refresh the inbox.")
                if document(repo)[1] != text:
                    raise ValueError("Decision changed. Refresh the inbox.")
                if "\ufffd" in text:
                    raise ValueError("Decision document must use UTF-8.")
                atomic_text(path, text[:end].rstrip() + f"\n- Answer: {option}\n\n" + text[end:], mode)
            hold = root / "state" / f"{task}.hold"
            try:
                reason = hold.read_text(encoding="utf-8").strip()
            except FileNotFoundError:
                reason = ""
            if reason in (f"decision: {ident}", ident):
                hold.unlink(missing_ok=True)
                queue_state.record(root, task, status="pending", next_step="decision answered")
    return {"id": ident, "task": task, "option": option}
