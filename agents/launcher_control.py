"""Shared JSON CLI and stdio MCP control for AZ AI Center."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

import decisions
import doctor
import handoff
import mcp_install
import models
import profiles
import queue_state
import runner_window
import schedule
import status

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 128 * 1024
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TEXT = {"type": "string", "minLength": 1}
CONFIRM = {"type": "boolean", "const": True}
QUEUE = {"runner": TEXT}
DRAFT = {"folder": TEXT, "prompt": TEXT, "goal": TEXT, "title": TEXT}
DRAFT_REQUIRED = ("folder", "prompt", "goal")
SERVICE = {"type": "string", "enum": list(profiles.SERVICES)}


def tool(description, properties=None, required=(), *, readonly=False, destructive=False):
    return {"description": description,
            "inputSchema": {"type": "object", "properties": properties or {},
                            "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": readonly, "destructiveHint": destructive}}


TOOLS = {
    "status": tool("Read the local services, agent and runner status.", readonly=True),
    "task_add": tool("Queue a local task in an existing Git worktree.", QUEUE | DRAFT, DRAFT_REQUIRED),
    "task_list": tool("List task IDs and states in the selected runner.", QUEUE, readonly=True),
    "task_show": tool("Read a task's title and state from the selected runner.",
                      QUEUE | {"task": TEXT}, ("task",), readonly=True),
    "task_cancel": tool("Move a pending task to removed/ after explicit user confirmation.",
                        QUEUE | {"task": TEXT, "confirm": CONFIRM}, ("task", "confirm"), destructive=True),
    "schedule_add": tool("Schedule a local task with either an ISO 8601 at (with offset) or a five-field UTC cron.",
                         QUEUE | DRAFT | {"at": TEXT, "cron": TEXT}, DRAFT_REQUIRED),
    "schedule_list": tool("List scheduled tasks and their next occurrence.", QUEUE, readonly=True),
    "schedule_remove": tool("Remove a schedule entry, leaving already queued tasks in place.",
                            QUEUE | {"id": TEXT}, ("id",), destructive=True),
    "decisions_list": tool("Read open project decisions for pending runner tasks.", QUEUE, readonly=True),
    "decisions_answer": tool("Record the user's chosen option in DECISIONS.md after explicit confirmation.",
                            QUEUE | {"task": TEXT, "id": TEXT, "revision": TEXT,
                                     "option": {"type": "integer", "minimum": 1}, "confirm": CONFIRM},
                            ("task", "id", "revision", "option", "confirm"), destructive=True),
    "models_list": tool("List local Ollama models and the download job.", readonly=True),
    "models_pull": tool("Start a download from the Ollama library after a disk capacity check.",
                        {"name": TEXT}, ("name",)),
    "models_remove": tool("Remove an installed Ollama model after explicit user confirmation.",
                          {"name": TEXT, "confirm": CONFIRM}, ("name", "confirm"), destructive=True),
    "services_start": tool("Start one installed local service.", {"service": SERVICE}, ("service",)),
    "services_stop": tool("Stop one managed local service.", {"service": SERVICE}, ("service",), destructive=True),
    "profiles_list": tool("List launcher profiles and current selection.", readonly=True),
    "profiles_switch": tool("Apply an available profile.", {"id": TEXT}, ("id",)),
    "doctor_run": tool("Run read-only diagnostics and return finding codes and counts.", readonly=True),
}


def validate(name, data):
    schema = TOOLS[name]["inputSchema"]
    if not isinstance(data, dict) or set(data) - schema["properties"].keys() or set(schema["required"]) - data.keys():
        raise ValueError("Invalid tool arguments.")
    for key, value in data.items():
        rule = schema["properties"][key]
        if rule["type"] == "string" and (not isinstance(value, str) or not value.strip() or len(value) > 24000):
            raise ValueError("Expected a nonempty string.")
        if rule["type"] == "integer" and (type(value) is not int or value < rule["minimum"]):
            raise ValueError("Expected a positive integer.")
        if rule.get("const") is True and value is not True:
            raise ValueError("Explicit confirmation is required.")
        if "enum" in rule and value not in rule["enum"]:
            raise ValueError("Unknown service.")


def selected_runner(value):
    homes = status.runner_homes()
    if value is None:
        primary = Path(os.getenv("RUNNER_HOME", Path.home() / "az-runner")).expanduser().resolve()
        if primary in homes:
            return primary
    selected = next((home for home in homes if str(home) == value), None)
    if selected is None:
        raise ValueError("Select an available runner.")
    return selected


def task_rows(root):
    for folder in ("pending", "done", "failed", "removed"):
        for path in sorted((root / folder).glob("*.md")):
            if path.is_file() and not path.is_symlink():
                yield path


def task_action(root, action, data):
    if action == "add":
        preview = runner_window.task_preview(data | {"id": f"task-{uuid4().hex[:12]}", "permissions": "safe"})
        return runner_window.write_task(root, preview["id"], preview["text"])
    if action == "list":
        return {"tasks": [{"task": path.stem, "folder": path.parent.name} for path in task_rows(root)]}
    name = runner_window.task_name(data["task"])
    if action == "show":
        path = next((path for path in task_rows(root) if path.stem == name), None)
        if path is None:
            raise ValueError("Task was not found.")
        header = runner_window.read_local(path, tail=False).partition("\n\n")[0]
        title = next((line[6:] for line in header.splitlines() if line.startswith("TITLE=")), None)
        state = queue_state.get(root, name) or {}
        return {"task": name, "folder": path.parent.name, "title": title,
                "status": state.get("status", path.parent.name) if path.parent.name != "removed" else "removed",
                "attempt": state.get("attempt", 0),
                "held": (root / "state" / f"{name}.hold").is_file() and path.parent.name == "pending"}
    with handoff.task_lock(root, name):
        pending = root / "pending" / f"{name}.md"
        removed = root / "removed" / pending.name
        if removed.is_file() and not pending.exists():
            return {"task": name, "folder": "removed"}
        if removed.exists() or not pending.is_file() or pending.is_symlink():
            raise ValueError("Task is no longer pending.")
        dependents = (path for path in task_rows(root) if path.parent.name == "pending" and path != pending)
        for path in dependents:
            header = runner_window.read_local(path, tail=False).partition("\n\n")[0]
            if any(name in line[9:].split() for line in header.splitlines() if line.startswith("REQUIRES=")):
                raise ValueError("A pending task depends on this task.")
        removed.parent.mkdir(mode=0o700, exist_ok=True)
        pending.rename(removed)
    return {"task": name, "folder": "removed"}


def service_action(action, service):
    from executors import _local_config

    stack_dir = os.path.expandvars(_local_config("AZ_STACK_DIR", str(Path.home() / "local-ai")).strip("'\""))
    result = subprocess.run(["bash", profiles.STACK, "profile-start" if action == "start" else "service-stop", service],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=75, env=os.environ | {"AZ_STACK_DIR": stack_dir})
    if result.returncode:
        raise ValueError("Service unavailable.")
    return {"service": service, "ok": True}


def dispatch(name, data):
    validate(name, data)
    group, _, action = name.partition("_")
    if group in ("task", "schedule", "decisions"):
        root = selected_runner(data.get("runner"))
        if group == "task":
            return task_action(root, action, data)
        if group == "schedule":
            if action == "list":
                return {"entries": [schedule.public(row) for row in schedule.load(root).values()]}
            if action == "remove":
                return schedule.remove(root, data["id"])
            spec = {key: data[key] for key in ("at", "cron") if key in data}
            if len(spec) != 1 or len(next(iter(spec.values()))) > 128:
                raise ValueError("Choose exactly one date or cron expression.")
            return schedule.add(root, {key: data[key] for key in DRAFT if key in data}, spec)
        if action == "list":
            return {"decisions": list(decisions.open_items(root))}
        return decisions.answer(root, data["task"], data["id"], data["revision"], data["option"])
    if group == "status":
        result = status.collect()
        result["runners"] = [{key: value for key, value in row.items() if key not in {"holds", "project"}}
                             for row in result["runners"]]
        return result
    if group == "models":
        if action == "list":
            return models.inventory()
        if action == "remove":
            return models.mutate("remove", data)
        request = {"source": "ollama", "value": data["name"]}
        estimate, _ = models.preview(request)
        return models.mutate("start", request | {"size": estimate["size"], "name_checked": estimate["name"]})
    if group == "services":
        return service_action(action, data["service"])
    if group == "profiles":
        return profiles.action(action, data)
    result = doctor.run_checks()
    result["findings"] = [{key: row[key] for key in ("check", "id", "state") if key in row}
                          for row in result["findings"]]
    return result


def redact(value, secrets):
    if isinstance(value, dict):
        return {doctor.redact(key, secrets): redact(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        return doctor.redact(value, secrets)
    return value


def operation(name, data):
    try:
        # Tools may call existing launchers. Keep all incidental output off the protocol.
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            result = dispatch(name, data)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return {"error": "Operation failed. Check arguments, explicit confirmation and local state."}
    return redact(result, doctor.known_secrets())


def serve():
    initialized = False
    version = None
    for raw in iter(lambda: sys.stdin.buffer.readline(LIMIT + 1), b""):
        ident = None
        code = -32700
        result = None
        try:
            if len(raw) > LIMIT:
                while raw and not raw.endswith(b"\n"):
                    raw = sys.stdin.buffer.readline(LIMIT + 1)
                raise ValueError
            request = json.loads(raw)
            code = -32600
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError
            ident = request.get("id")
            if "id" in request and type(ident) not in (str, int):
                ident = None
                raise ValueError
            if isinstance(ident, str) and (len(ident) > 128 or redact(ident, doctor.known_secrets()) != ident):
                ident = None
                raise ValueError
            method = request.get("method")
            if not isinstance(method, str):
                raise ValueError
            if "id" not in request:
                if method == "notifications/initialized" and version:
                    initialized = True
                continue
            params = request.get("params", {})
            code = -32602
            if not isinstance(params, dict):
                raise ValueError
            if method == "initialize" and not version:
                offered = params.get("protocolVersion")
                if not isinstance(offered, str):
                    raise ValueError
                version = offered if offered in VERSIONS else VERSIONS[0]
                result = {"protocolVersion": version, "capabilities": {"tools": {}},
                          "serverInfo": {"name": "az-ai-center", "version": "1.0.0"}}
            elif method == "ping":
                result = {}
            elif not initialized:
                code = -32002
            elif method == "tools/list":
                result = {"tools": [{"name": name} | description for name, description in TOOLS.items()]}
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str) or name not in TOOLS:
                    raise ValueError
                value = operation(name, params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                          "isError": "error" in value}
                if version in VERSIONS[:2]:
                    result["structuredContent"] = value
            else:
                code = -32601
        except (UnicodeError, ValueError, RecursionError):
            pass
        response = {"jsonrpc": "2.0", "id": ident}
        if result is None:
            message = {-32700: "Parse error", -32600: "Invalid request", -32601: "Method not found",
                       -32602: "Invalid params", -32002: "Server not initialized"}[code]
            response["error"] = {"code": code, "message": message}
        else:
            response["result"] = result
        print(json.dumps(response, ensure_ascii=True), flush=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="az-agents", description=__doc__)
    groups = parser.add_subparsers(dest="group", required=True)
    mcp = groups.add_parser("mcp")
    installer = mcp.add_subparsers(dest="mcp_action").add_parser("install")
    installer.add_argument("--target", choices=("claude", "codex", "all"), required=True)
    for group in ("task", "schedule", "decisions"):
        command = groups.add_parser(group)
        command.add_argument("action", choices=[name.partition("_")[2] for name in TOOLS if name.startswith(group + "_")])
        command.add_argument("--json", action="store_true", help="JSON is the default format; arguments are read on stdin")
    args = parser.parse_args()
    if args.group == "mcp" and not args.mcp_action:
        serve()
        return 0
    try:
        if args.group == "mcp":
            result = mcp_install.install(args.target, ROOT)
            result = redact(result, doctor.known_secrets())
        else:
            raw = sys.stdin.buffer.read(LIMIT + 1) if not sys.stdin.isatty() else b""
            if len(raw) > LIMIT:
                raise ValueError
            result = operation(f"{args.group}_{args.action}", json.loads(raw or b"{}"))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        result = {"error": "Invalid input or client configuration. Existing entries are preserved."}
    print(json.dumps(result, ensure_ascii=True))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
