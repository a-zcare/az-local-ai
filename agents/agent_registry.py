#!/usr/bin/env python3
"""JSON settings and interactive adapters for az-agents."""
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys

import executors

TOOL_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL",
            "ANTHROPIC_BASE_URL", "DEEPSEEK_API_KEY", "CLAUDECODE", "AZ_AGENT_SYSTEM_INSTRUCTIONS",
            "AZ_AGENT_MODEL")
FIELDS = {"title", "enabled", "model", "local", "roles", "argv", "interactive_argv",
          "limit_markers", "api_key_env", "base_url", "backend"}


def adapter_env(entry, credential=None):
    names = {*TOOL_ENV, *(row.get("api_key_env") for row in executors.load().values())}
    env = {name: value for name, value in os.environ.items() if name not in names}
    if credential:
        env[credential[0]] = credential[1]
    instruction = executors.local_instruction(entry)
    if instruction:
        env["AZ_AGENT_SYSTEM_INSTRUCTIONS"] = instruction
    if entry.get("model"):
        env["AZ_AGENT_MODEL"] = entry["model"]
    return env


def codex_options(entry):
    if entry["backend"] == "api":
        provider = "model_providers.az_api"
        fields = {"model_provider": "az_api", "web_search": "disabled", f"{provider}.name": "AZ API",
                  f"{provider}.base_url": entry["base_url"], f"{provider}.env_key": entry["api_key_env"],
                  f"{provider}.wire_api": "responses", f"{provider}.requires_openai_auth": False}
    else:
        fields = {}
        instruction = executors.local_instruction(entry)
        if instruction:
            fields["developer_instructions"] = instruction
    return [part for key, value in fields.items() for part in ("-c", f"{key}={json.dumps(value)}")]


def interactive_argv(entry, full):
    backend = entry["backend"]
    model = entry.get("model")
    if backend == "command":
        return entry.get("interactive_argv", [])
    if backend == "api":
        return ["codex", *codex_options(entry), "--sandbox", "workspace-write",
                "-m", model] if model else []
    if backend == "claude":
        argv = ["claude"] + (["--model", model] if model else [])
        return argv + (["--dangerously-skip-permissions"] if full else [])
    if backend == "codex":
        argv = ["codex"] + (["-m", model] if model else [])
        return argv + (["--dangerously-bypass-approvals-and-sandbox"] if full else [])
    from runner import local_config
    profile = os.path.expanduser(os.path.expandvars(local_config("QWEN_CODEX_HOME", "$HOME/.codex-qwen")))
    model = model or local_config("QWEN_MODEL", "qwen3.5:9b")
    return ["env", f"CODEX_HOME={profile}", "codex", "--oss", "--local-provider", "ollama",
            "-m", model, *codex_options(entry)]


def readiness(ident, entry, interactive=False):
    if entry["enabled"] and entry.get("api_key_env") and not executors.key_for(entry):
        return "key-required"
    if entry["enabled"] and entry["backend"] == "api" and not entry.get("model"):
        return "model-required"
    if not executors.configured(ident, entry):
        return "off"
    if interactive:
        argv = interactive_argv(entry, False)
        executable = "codex" if entry["backend"] == "qwen" else (argv[0] if argv else "")
        if not executable or not shutil.which(executable):
            return "unavailable"
    return "ready"


def view():
    registry = executors.load()
    prefs = executors.preferences()
    legacy = executors._local_config("AGENT_ORDER", "").split(",")
    legacy = [ident for part in legacy if (ident := part.strip()) in registry]
    ids = executors.ordered(registry, list(dict.fromkeys(legacy + executors.ordered(registry))))
    rows = []
    for ident in ids:
        entry = registry[ident]
        rows.append({"id": ident, **entry, "state": readiness(ident, entry),
                     "interactive": readiness(ident, entry, interactive=True) == "ready"})
    return {"agents": rows, "roles": executors.ROLES,
            "preferences": {"auto_switch": executors.auto_switch(),
                            "cooldown_seconds": int(executors._local_config("COOLDOWN_SEC", "1800")),
                            "max_attempts": int(executors._local_config("MAX_ATTEMPTS", "3")),
                            "allow_critical_paid": False, "safe_local": False, **prefs}}


def dispatch(action, data):
    if action == "status":
        return view()
    if action == "preferences":
        executors.save(settings=data)
    elif action == "order":
        order = data.get("order")
        if not isinstance(order, list):
            raise ValueError("Order must be a list of agent IDs.")
        executors.save(order=order)
    elif action == "save":
        ident, changes = data.get("id"), data.get("values")
        if (not isinstance(ident, str) or not executors.ID.fullmatch(ident) or ident in ("auto", "script")
                or not isinstance(changes, dict) or not changes.keys() <= FIELDS):
            raise ValueError("Invalid agent ID or fields.")
        old = executors.load().get(ident, {})
        if ident in executors.DEFAULTS:
            changes = {key: value for key, value in changes.items() if key != "backend"}
            if changes.keys() - ({"enabled", "model"} if ident != "deepseek"
                                 else {"enabled", "model", "argv", "interactive_argv", "limit_markers"}):
                raise ValueError("Only launch preferences are editable for built-in agents.")
        else:
            backend = changes.get("backend", old.get("backend", "command"))
            if backend not in ("command", "api"):
                raise ValueError("Select a command or API adapter.")
            changes = {**changes, "backend": backend,
                       "paid": backend == "api" or bool(changes.get("api_key_env", old.get("api_key_env")))}
        from accounts import read_keys, secrets_path
        keys = read_keys(secrets_path()).values()
        fields = json.dumps(changes, ensure_ascii=False)
        if any(key in fields for key, _ in keys):
            raise ValueError("Enter API keys only in Accounts.")
        entry = {**old, **changes}
        if entry.get("enabled") and entry.get("api_key_env") and not executors.key_for(entry):
            raise ValueError("Save the API key in Accounts before enabling this agent.")
        if entry.get("enabled") and entry["backend"] == "api" and not entry.get("model"):
            raise ValueError("Choose a model before enabling this API agent.")
        if ident not in executors.DEFAULTS and entry["backend"] == "command":
            changes["account_opt_in"] = bool(entry.get("enabled") and entry.get("api_key_env"))
        executors.save_override(ident, changes)
    else:
        raise ValueError("Unknown Agents operation.")
    return view()


def auto_order(local_ok, directory):
    from runner import agent_order, number, qwen_ready
    import time
    registry = executors.load()
    legacy = executors._local_config("AGENT_ORDER", "")
    profile = executors.active_profile()
    ids = executors.ordered(registry, agent_order(legacy, registry) if legacy and not (profile and profile["order"]) else None)
    for ident in ids:
        entry = registry[ident]
        if entry.get("kind") == "images" or readiness(ident, entry, interactive=True) != "ready":
            continue
        critical = os.getenv("CRITICAL") == "yes"
        if entry["local"] and (not local_ok or critical):
            continue
        if entry["paid"] and executors.runnable(ident, entry, None, critical):
            continue
        if number(directory / f"{ident}.blocked") > time.time():
            if not executors.auto_switch():
                return
            continue
        if entry["backend"] == "qwen" and not qwen_ready({"QWEN_MODEL": entry.get("model")}):
            continue
        print(ident)


def transcript(argv, env, logfile, key):
    """Forward terminal output and mask the selected key before writing the transcript."""
    command = ["script", "-qfec", shlex.join(argv), "/dev/null"]
    with Path(logfile).open("wb", buffering=0) as log, subprocess.Popen(
            command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        previous = signal.signal(signal.SIGTERM, lambda *_: child.terminate() if child.poll() is None else None)
        try:
            secret = key.encode()
            pending = b""
            while chunk := os.read(child.stdout.fileno(), 8192):
                pending = (pending + chunk).replace(secret, b"[REDACTED]")
                # Keep a partial match across pipe reads without buffering the whole TUI.
                suffix = next((size for size in range(min(len(pending), len(secret) - 1), 0, -1)
                               if pending.endswith(secret[:size])), 0)
                output, pending = (pending[:-suffix], pending[-suffix:]) if suffix else (pending, b"")
                log.write(output)
                sys.stdout.buffer.write(output)
                sys.stdout.buffer.flush()
            log.write(pending)
            sys.stdout.buffer.write(pending)
            sys.stdout.buffer.flush()
            return child.wait()
        finally:
            signal.signal(signal.SIGTERM, previous)


def launch(ident, full, prompt, logfile=None):
    entry = executors.load().get(ident)
    if not entry or readiness(ident, entry, interactive=True) != "ready":
        raise ValueError("This agent is unavailable. Check the registry and Accounts.")
    if entry["paid"] and executors.runnable(ident, entry, None, os.getenv("CRITICAL") == "yes"):
        raise ValueError("Critical tasks require explicit permission to use paid agents.")
    argv = interactive_argv(entry, full)
    backend = entry["backend"]
    if backend in ("claude", "codex", "qwen"):
        from skill_kit import render
        guidance = render(backend, Path.cwd())
        prompt = "\n\n".join(filter(None, (prompt, guidance)))
    if prompt:
        argv += [prompt] if backend == "command" else ["--", prompt]
    key = executors.key_for(entry)
    if entry.get("api_key_env") and not key:
        raise ValueError("The API key is unavailable.")
    if key and any(key in part for part in argv):
        raise ValueError("Remove the API key from the command and use Accounts.")
    env = adapter_env(entry, (entry["api_key_env"], key) if key else None)
    if logfile and key:
        return transcript(argv, env, logfile, key)
    if logfile:
        os.execvpe("script", ["script", "-qfec", shlex.join(argv), logfile], env)
    os.execvpe(argv[0], argv, env)


def main(args):
    try:
        action, *params = args
        if action == "launch":
            ident, full, prompt, *logfile = params
            return launch(ident, full == "1", prompt, *logfile)
        if action == "auto-order":
            auto_order(params[0] == "1", Path(params[1]))
        elif action == "auto-switch":
            return 0 if executors.auto_switch() else 1
        elif action == "auto-attempts":
            print(executors.preferences().get("max_attempts", int(executors._local_config("MAX_ATTEMPTS", "3"))))
        elif action == "local-enabled":
            entry = executors.load()["qwen"]
            return 0 if executors.configured("qwen", entry) else 1
        elif action in ("status", "preferences", "order", "save"):
            data = json.loads(sys.stdin.read(65537)) if action != "status" else {}
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            print(json.dumps(dispatch(action, data), ensure_ascii=False))
        else:
            raise ValueError("Unknown Agents operation.")
        return 0
    except (OSError, ValueError, KeyError, IndexError) as error:
        message = str(error) if type(error) is ValueError else "Agents operation failed."
        if args and args[0] in ("status", "preferences", "order", "save"):
            print(json.dumps({"error": message}))
        else:
            print(message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
