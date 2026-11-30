#!/usr/bin/env python3
"""Executor (model) registry with roles, priority and switch order.

Defaults live here; the owner's overrides live in
``$XDG_CONFIG_HOME/az-agents/executors.json`` as ``{"executors": {id: {...}}}``.
Only fields present in the override replace the defaults, so updates add new
defaults without discarding local choices.
"""
import copy
import json
import os
from pathlib import Path
import re

ROLES = ("analysis", "coding", "images", "audit", "tests", "report")
BACKENDS = ("claude", "codex", "qwen", "command")
LOCAL_ROLES = ("audit", "tests")
ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

DEFAULTS = {
    "claude": {"backend": "claude", "priority": 1, "enabled": True, "local": False, "paid": False,
               "roles": ["analysis", "coding", "audit", "tests", "report"],
               "title": "Claude Code (subscription)"},
    "codex": {"backend": "codex", "priority": 2, "enabled": True, "local": False, "paid": False,
              "roles": ["coding", "tests", "analysis", "report", "audit"],
              "title": "GPT / Codex CLI (subscription)"},
    "deepseek": {"backend": "command", "priority": 5, "enabled": False, "local": False, "paid": True,
                 "roles": ["analysis", "coding"], "argv": [], "api_key_env": "DEEPSEEK_API_KEY",
                 "title": "DeepSeek API (paid, off by default; needs argv and an explicit enable)"},
    "qwen": {"backend": "qwen", "priority": 3, "enabled": True, "local": True, "paid": False,
             "roles": ["audit", "tests"], "model": "",
             "title": "Local model through Ollama (audit and tests only)"},
    "comfyui": {"backend": "command", "priority": 4, "enabled": True, "local": True, "paid": False,
                "roles": ["images"], "argv": [], "kind": "images",
                "title": "Local ComfyUI image generation (configure argv to enable)"},
}


def config_dir():
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents"


def registry_path():
    return config_dir() / "executors.json"


def _local_config(name, default):
    path = config_dir() / "config"
    try:
        match = re.search(rf"^{name}=([^\s#]+)", path.read_text(encoding="utf-8"), re.M)
    except OSError:
        match = None
    return os.getenv(name, match.group(1) if match else default)


def validate_entry(ident, entry):
    if not ID.match(ident):
        raise ValueError(f"executor id {ident!r} must match {ID.pattern}")
    if entry.get("backend") not in BACKENDS:
        raise ValueError(f"{ident}: backend must be one of {', '.join(BACKENDS)}")
    roles = entry.get("roles")
    if not isinstance(roles, list) or not roles or any(role not in ROLES for role in roles):
        raise ValueError(f"{ident}: roles must be a non-empty list of {', '.join(ROLES)}")
    if not isinstance(entry.get("priority"), int) or not 0 <= entry["priority"] <= 99:
        raise ValueError(f"{ident}: priority must be an integer 0..99")
    for flag in ("enabled", "local", "paid"):
        if not isinstance(entry.get(flag), bool):
            raise ValueError(f"{ident}: {flag} must be true or false")
    argv = entry.get("argv", [])
    if not isinstance(argv, list) or any(not isinstance(part, str) or not part for part in argv):
        raise ValueError(f"{ident}: argv must be a list of non-empty strings")
    key_env = entry.get("api_key_env", "")
    if not isinstance(key_env, str) or (key_env and (
            entry["backend"] != "command" or entry["local"]
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}_API_KEY", key_env))):
        raise ValueError(f"{ident}: api_key_env must be an API key variable for a remote command adapter")
    if entry.get("local") and entry.get("kind") != "images" and any(
            role not in LOCAL_ROLES for role in roles):
        raise ValueError(f"{ident}: local text models may only take roles {', '.join(LOCAL_ROLES)}")
    if not isinstance(entry.get("model", ""), str):
        raise ValueError(f"{ident}: model must be a string")
    return entry


def load():
    registry = copy.deepcopy(DEFAULTS)
    try:
        data = json.loads(registry_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    overrides = data.get("executors", {}) if isinstance(data, dict) else None
    if not isinstance(overrides, dict):
        raise ValueError(f"{registry_path()}: expected {{\"executors\": {{...}}}}")
    for ident, entry in overrides.items():
        if not isinstance(entry, dict):
            raise ValueError(f"{ident}: entry must be an object")
        registry[ident] = {**registry.get(ident, {"enabled": False, "local": False, "paid": False,
                                                    "priority": 50, "roles": []}), **entry}
    for ident, entry in registry.items():
        validate_entry(ident, entry)
    return registry


def save_override(ident, changes):
    path = registry_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {"executors": {}}
    data.setdefault("executors", {}).setdefault(ident, {}).update(changes)
    merged = {**DEFAULTS.get(ident, {"enabled": False, "local": False, "paid": False,
                                     "priority": 50, "roles": []}), **data["executors"][ident]}
    validate_entry(ident, merged)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)
    return merged


def enabled(ident, entry):
    """Registry flag combined with the existing AZ AI Center switches."""
    if not entry.get("enabled"):
        return False
    backend = entry["backend"]
    if backend == "qwen":
        return _local_config("LOCAL_AI", "off") == "on"
    if backend in ("claude", "codex"):
        return _local_config(f"{backend.upper()}_ENABLED", "on") == "on"
    if entry.get("paid") and _local_config("ALLOW_PAID", "off") != "on":
        return False
    return bool(entry.get("argv"))


def runnable(ident, entry, role, critical=False, allow_weak=False, explicit=False):
    """Why an executor may not take a stage, or None when it may."""
    if role and role not in entry["roles"] and not explicit:
        return f"{ident} has no role {role}"
    if entry.get("local") and entry.get("kind") != "images":
        if role not in LOCAL_ROLES:
            return f"local model {ident} only takes audit/tests"
        if critical and not allow_weak:
            return f"critical task needs explicit permission for local model {ident}"
    if entry.get("paid") and not entry.get("enabled"):
        return f"{ident} is paid and disabled"
    return None


def order_for(role=None, executor="auto", fallback=(), critical=False, allow_weak=False,
              forced=None, registry=None, listed_only=False):
    """Ordered candidate executors for one task or stage.

    ``forced`` (from a handoff) goes first, then the stage executor, the stage
    fallbacks, then every other registry executor with the role by priority.
    Executors that are disabled or not allowed for the role are dropped.
    """
    registry = registry or load()
    wanted = []
    for ident in (forced, None if executor in (None, "", "auto") else executor, *fallback):
        if ident and ident not in wanted:
            if ident not in registry:
                raise ValueError(f"unknown executor {ident}")
            wanted.append(ident)
    by_role = sorted((ident for ident, entry in registry.items() if not role or role in entry["roles"]),
                     key=lambda ident: (registry[ident]["priority"], ident))
    ordered = wanted if listed_only else wanted + [ident for ident in by_role if ident not in wanted]
    explicit = {forced, executor} - {None, "", "auto"}
    result = []
    for ident in ordered:
        entry = registry[ident]
        if not enabled(ident, entry):
            continue
        # An executor named in the task file is the user's explicit choice.
        if runnable(ident, entry, role, critical, allow_weak or ident in explicit, ident in explicit):
            continue
        result.append(ident)
    return result


def describe(registry=None):
    registry = registry or load()
    rows = []
    for ident, entry in sorted(registry.items(), key=lambda item: (item[1]["priority"], item[0])):
        rows.append({"id": ident, "active": enabled(ident, entry), **entry})
    return rows
