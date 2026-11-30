#!/usr/bin/env python3
"""Executor (model) registry with roles, priority and switch order.

Read legacy executor overrides, then apply the shared agents.json settings.
"""
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from profiles import active_profile
from urllib.parse import urlsplit

ROLES = ("analysis", "coding", "images", "audit", "tests", "report")
BACKENDS = ("claude", "codex", "qwen", "command", "api")
LOCAL_ROLES = ("audit", "tests")
ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

DEFAULTS = {
    "claude": {"backend": "claude", "priority": 1, "enabled": True, "local": False, "paid": False,
               "roles": ["analysis", "coding", "audit", "tests", "report"],
               "title": "Claude Code (subscription)"},
    "codex": {"backend": "codex", "priority": 2, "enabled": True, "local": False, "paid": False,
              "roles": ["coding", "tests", "analysis", "report", "audit"],
              "title": "GPT / Codex CLI (subscription)"},
    "deepseek": {"backend": "api", "priority": 5, "enabled": False, "local": False, "paid": True,
                 "roles": ["analysis", "coding"], "api_key_env": "DEEPSEEK_API_KEY",
                 "base_url": "https://api.deepseek.com", "model": "",
                 "title": "DeepSeek API"},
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
    return config_dir() / "agents.json"


def _local_config(name, default):
    path = config_dir() / "config"
    try:
        match = re.search(rf"^{name}=([^\s#]+)", path.read_text(encoding="utf-8"), re.M)
    except OSError:
        match = None
    return os.getenv(name, match.group(1) if match else default)


def validate_entry(ident, entry):
    if not ID.fullmatch(ident):
        raise ValueError(f"executor id {ident!r} must match {ID.pattern}")
    if entry.get("backend") not in BACKENDS:
        raise ValueError(f"{ident}: backend must be one of {', '.join(BACKENDS)}")
    roles = entry.get("roles")
    if not isinstance(roles, list) or not roles or any(role not in ROLES for role in roles):
        raise ValueError(f"{ident}: roles must be a non-empty list of {', '.join(ROLES)}")
    if type(entry.get("priority")) is not int or not 0 <= entry["priority"] <= 99:
        raise ValueError(f"{ident}: priority must be an integer 0..99")
    for flag in ("enabled", "local", "paid"):
        if not isinstance(entry.get(flag), bool):
            raise ValueError(f"{ident}: {flag} must be true or false")
    if "account_opt_in" in entry and not isinstance(entry["account_opt_in"], bool):
        raise ValueError(f"{ident}: invalid account opt-in")
    for field in ("argv", "interactive_argv", "limit_markers"):
        values = entry.get(field, [])
        if not isinstance(values, list) or len(values) > 64 or any(
                not isinstance(part, str) or not part or len(part) > 4096 or "\0" in part for part in values):
            raise ValueError(f"{ident}: invalid {field}")
    key_env = entry.get("api_key_env", "")
    if not isinstance(key_env, str) or (key_env and (
            entry["backend"] not in ("api", "command") or entry["local"]
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}_API_KEY", key_env))):
        raise ValueError(f"{ident}: invalid API key variable")
    if entry["backend"] == "api":
        base_url = entry.get("base_url", "")
        url = urlsplit(base_url) if isinstance(base_url, str) else urlsplit("")
        if (not url.hostname or url.scheme != "https" or url.username is not None or url.query or url.fragment
                or any(ord(char) <= 32 for char in base_url) or not entry["paid"] or not key_env):
            raise ValueError(f"{ident}: API adapters require an HTTPS base URL and a credential variable")
        if ident == "deepseek" and base_url != DEFAULTS["deepseek"]["base_url"]:
            raise ValueError("DeepSeek uses https://api.deepseek.com")
    if entry.get("local") and entry.get("kind") != "images" and any(
            role not in LOCAL_ROLES for role in roles):
        raise ValueError(f"{ident}: local text models may only take roles {', '.join(LOCAL_ROLES)}")
    for field in ("model", "title"):
        value = entry.get(field, "")
        if not isinstance(value, str) or len(value) > 200 or any(ord(char) < 32 for char in value):
            raise ValueError(f"{ident}: invalid {field}")
    return entry


def read_document(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Agent registry must be a JSON object.")
    return data


def merge(document):
    registry = copy.deepcopy(DEFAULTS)
    legacy = read_document(config_dir() / "executors.json")
    legacy_entries = legacy.get("executors", {})
    deepseek = legacy_entries.get("deepseek") if isinstance(legacy_entries, dict) else None
    if isinstance(deepseek, dict) and deepseek.get("argv") and "backend" not in deepseek:
        deepseek["backend"] = "command"
    for source in (legacy_entries, document.get("agents", {})):
        if not isinstance(source, dict):
            raise ValueError("Agent entries must be an object.")
        for ident, entry in source.items():
            if not isinstance(entry, dict):
                raise ValueError(f"{ident}: entry must be an object")
            registry[ident] = {**registry.get(ident, {"enabled": False, "local": False, "paid": False,
                                                     "priority": 50, "roles": []}), **entry}
    for ident, entry in registry.items():
        validate_entry(ident, entry)
    order = document.get("order")
    if order is not None and (not isinstance(order, list) or not order or any(
            not isinstance(ident, str) or ident not in registry for ident in order)
            or len(order) != len(set(order))):
        raise ValueError("Order must list distinct registry agents.")
    return registry


def load():
    return merge(read_document(registry_path()))


def preferences(document=None):
    if document is None:
        document = read_document(registry_path())
    values = document.get("preferences", {})
    if not isinstance(values, dict):
        raise ValueError("Invalid agent preferences.")
    for key, value in values.items():
        if key in ("safe_local", "allow_critical_paid", "auto_switch"):
            if type(value) is bool:
                continue
        elif key in ("cooldown_seconds", "max_attempts"):
            low, high = (0, 604800) if key == "cooldown_seconds" else (1, 100)
            if type(value) is int and low <= value <= high:
                continue
        raise ValueError(f"Invalid agent preference {key}.")
    return values


def save(*, ident=None, changes=None, order=None, settings=None):
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (path.parent / ".agents.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        document = read_document(path)
        if ident is not None:
            document.setdefault("agents", {}).setdefault(ident, {}).update(changes)
        if order is not None:
            document["order"] = order
        if settings is not None:
            document.setdefault("preferences", {}).update(settings)
        registry = merge(document)
        preferences(document)
        fd, temp = tempfile.mkstemp(prefix=".agents.", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(document, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return registry.get(ident)


def save_override(ident, changes):
    return save(ident=ident, changes=changes)


def ordered(registry, legacy_order=None):
    priority = sorted(registry, key=lambda ident: (registry[ident]["priority"], ident))
    profile = active_profile()
    if profile and profile["order"]:
        preferred = [ident for ident in profile["order"] if ident in registry]
        return preferred + [ident for ident in priority if ident not in preferred]
    configured = read_document(registry_path()).get("order")
    if configured is not None:
        return configured + [ident for ident in priority if ident not in configured]
    if legacy_order:
        return legacy_order
    return priority


def configured(ident, entry):
    """Registry flag combined with the existing AZ AI Center switches."""
    if not entry.get("enabled"):
        return False
    backend = entry["backend"]
    profile = active_profile() if entry.get("local") or backend == "qwen" else None
    if profile and not profile["local_ai"]:
        return False
    if backend == "qwen":
        return bool(profile) or _local_config("LOCAL_AI", "off") == "on"
    if backend in ("claude", "codex"):
        explicit = read_document(registry_path()).get("agents", {}).get(ident, {})
        return "enabled" in explicit or _local_config(f"{backend.upper()}_ENABLED", "on") == "on"
    if backend == "api":
        return bool(entry.get("model"))
    if (entry.get("paid") and not entry.get("account_opt_in")
            and _local_config("ALLOW_PAID", "off") != "on"):
        return False
    return bool(entry.get("argv") or entry.get("interactive_argv"))


def key_for(entry):
    if not entry.get("api_key_env"):
        return None
    from accounts import credential
    try:
        return credential(entry["api_key_env"])
    except (OSError, ValueError):
        return None


def enabled(ident, entry):
    return configured(ident, entry) and (not entry.get("api_key_env") or bool(key_for(entry)))


def auto_switch():
    return preferences().get("auto_switch", _local_config("AUTO_SWITCH", "on") == "on")


def local_instruction(entry):
    if entry.get("local") and entry.get("kind") != "images" and preferences().get("safe_local", False):
        return ("Follow applicable safety rules. Decline requests that would enable harm, "
                "protect credentials and personal data, and require authorization for sensitive actions.")
    return ""


def runnable(ident, entry, role, critical=False, allow_weak=False, explicit=False):
    """Why an executor may not take a stage, or None when it may."""
    if role and role not in entry["roles"] and not explicit:
        return f"{ident} has no role {role}"
    if entry.get("local") and entry.get("kind") != "images":
        if role not in LOCAL_ROLES:
            return f"local model {ident} only takes audit/tests"
        if critical and not allow_weak:
            return f"critical task needs explicit permission for local model {ident}"
    if entry.get("paid") and critical and not preferences().get("allow_critical_paid", False):
        return f"critical task requires explicit permission for paid agent {ident}"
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
    by_role = [ident for ident in ordered(registry) if not role or role in registry[ident]["roles"]]
    candidates = wanted if listed_only else wanted + [ident for ident in by_role if ident not in wanted]
    explicit = {forced, executor} - {None, "", "auto"}
    result = []
    for ident in candidates:
        entry = registry[ident]
        if not enabled(ident, entry) or (entry["backend"] == "command" and not entry.get("argv")):
            continue
        # An executor named in the task file is the user's explicit choice.
        if runnable(ident, entry, role, critical, allow_weak or ident in explicit, ident in explicit):
            continue
        result.append(ident)
    return result


def describe(registry=None):
    registry = registry or load()
    rows = []
    for ident in ordered(registry):
        entry = registry[ident]
        rows.append({"id": ident, "active": enabled(ident, entry), **entry})
    return rows
