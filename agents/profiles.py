"""Opt-in launcher profiles. Switching adds services and never stops existing work."""
from contextlib import contextmanager
from http.client import HTTPException
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

SECTIONS = ("home", "chat", "images", "agents", "runner", "skills", "models", "services",
            "accounts", "schedule", "decisions", "setup", "doctor", "backups", "profiles", "updates", "settings")
REQUIRED = ("home", "profiles", "settings")
SERVICES = ("ollama", "qdrant", "searxng", "open-webui", "comfyui", "n8n", "litellm", "mcp")
AI_SERVICES = {"ollama", "open-webui", "comfyui", "litellm"}
CLOUD_SECTIONS = ("agents", "runner", "schedule", "decisions", "skills", "accounts")
STACK = Path(__file__).resolve().parent / "stack/control.sh"
DEFAULT = {"enabled": False, "active": None, "revision": 0, "custom": {}}


class ProfileError(ValueError):
    pass


def config_dir():
    return Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents"


def preset(services=(), sections=(), order=("claude", "codex"), local_ai=False, models=()):
    return {"services": list(services), "sections": [*REQUIRED, *sections], "order": list(order),
            "local_ai": local_ai, "models": list(models)}


BUILTINS = {
    "work": preset(("qdrant", "searxng"), (*CLOUD_SECTIONS, "services", "setup", "doctor", "backups", "updates")),
    "cloud": preset(sections=CLOUD_SECTIONS),
    "minimal": preset(sections=("runner",), order=("codex", "claude")),
    "local": preset(("ollama", "qdrant"), (*CLOUD_SECTIONS, "chat", "images", "models", "services", "setup", "doctor"),
                    ("qwen", "codex", "claude"), local_ai=True, models=("qwen3.5:9b",)),
}


def names(values, allowed, limit=100):
    if (not isinstance(values, list) or len(values) > limit or any(
            not isinstance(value, str) or not allowed(value) for value in values)
            or len(values) != len(set(values))):
        raise ProfileError("invalid")
    return values


def validate(profile):
    if (not isinstance(profile, dict) or profile.keys() != {"name", "services", "sections", "order", "local_ai", "models"}
            or type(profile["local_ai"]) is not bool):
        raise ProfileError("invalid")
    name = profile["name"]
    if (not isinstance(name, str) or not name.strip() or len(name) > 60
            or any(not char.isprintable() for char in name)):
        raise ProfileError("name")
    services = names(profile["services"], SERVICES.__contains__)
    sections = names(profile["sections"], SECTIONS.__contains__)
    order = names(profile["order"], re.compile(r"[a-z][a-z0-9-]{0,31}").fullmatch)
    models = names(profile["models"], re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,199}").fullmatch, 8)
    if not profile["local_ai"] and (models or AI_SERVICES.intersection(services)):
        raise ProfileError("local_required")
    if (models or {"open-webui", "litellm"}.intersection(services)) and "ollama" not in services:
        raise ProfileError("ollama_required")
    return profile | {"name": name.strip(), "sections": list(dict.fromkeys([*REQUIRED, *sections])),
                      "order": order, "models": models}


def load():
    try:
        document = json.loads((config_dir() / "profiles.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return DEFAULT
    if (not isinstance(document, dict) or document.keys() != DEFAULT.keys()
            or type(document["enabled"]) is not bool or type(document["revision"]) is not int
            or not isinstance(document["custom"], dict) or len(document["custom"]) > 50
            or document["active"] is not None and not isinstance(document["active"], str)):
        raise ProfileError("storage")
    custom = {ident: validate(value) for ident, value in document["custom"].items()
              if re.fullmatch(r"[a-f0-9]{32}", ident)}
    selected = document["active"]
    if len(custom) != len(document["custom"]) or (selected is not None and selected not in BUILTINS | custom):
        raise ProfileError("storage")
    if document["enabled"] and selected is None:
        raise ProfileError("storage")
    return document | {"custom": custom}


def summary(document=None):
    if document is None:
        try:
            document = load()
        except (OSError, ValueError):
            return {"enabled": False, "active": None, "revision": None}
    selected = document["active"] if document["enabled"] else None
    return {"enabled": document["enabled"], "active": selected, "revision": document["revision"]}


def active_profile():
    try:
        document = load()
    except (OSError, ValueError):
        return None
    if document["enabled"]:
        return (BUILTINS | document["custom"])[document["active"]]
    return None


def view(document):
    return summary(document) | {
        "selected": document["active"],
        "profiles": [{"id": ident, "built_in": ident in BUILTINS, **profile}
                     for ident, profile in (BUILTINS | document["custom"]).items()],
        "services": SERVICES,
        "sections": SECTIONS,
        "required_sections": REQUIRED,
    }


@contextmanager
def lock(name):
    folder = config_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / name).open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProfileError("busy") from None
        yield


def save(document):
    with tempfile.NamedTemporaryFile(mode="w", dir=config_dir(), encoding="utf-8", delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(document, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(config_dir() / "profiles.json")
        finally:
            temp.unlink(missing_ok=True)


def start_service(service):
    from executors import _local_config

    stack_dir = os.path.expandvars(_local_config("AZ_STACK_DIR", str(Path.home() / "local-ai")).strip("'\""))
    result = subprocess.run(["bash", STACK, "profile-start", service], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=35,
                            env=os.environ | {"AZ_STACK_DIR": stack_dir})
    return "started" if result.returncode == 0 else "unavailable"


def runner_active(home):
    # The runner already owns this lock. Never create or alter queue state.
    try:
        with (home / "state/lock").open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def ollama(path, data=None):
    from http.client import HTTPConnection

    connection = HTTPConnection("127.0.0.1", 11434, timeout=10)
    try:
        connection.request("POST" if data else "GET", "/api/" + path,
                           body=json.dumps(data) if data else None,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("Ollama is unavailable.")
        return json.load(response)
    finally:
        connection.close()


def warm_models(models):
    from models import canonical, job_lock, local_models, ModelError
    from status import runner_homes

    results = dict.fromkeys(models, "unavailable")
    selected = {canonical(name) for name in models}
    try:
        fd = job_lock()
    except OSError:
        return dict.fromkeys(models, "deferred")
    try:
        if any(runner_active(home) for home in runner_homes()):
            return dict.fromkeys(models, "deferred")
        installed = {canonical(row["name"]): row["name"] for row in local_models()}
        for name in models:
            if canonical(name) not in installed:
                continue
            try:
                if any(runner_active(home) for home in runner_homes()):
                    results[name] = "deferred"
                    continue
                resident = {canonical(row["name"]) for row in ollama("ps")["models"]}
                if canonical(name) in resident:
                    results[name] = "started"
                    continue
                if resident - selected:
                    results[name] = "deferred"
                    continue
                ollama("generate", {"model": installed[canonical(name)], "keep_alive": "5m", "stream": False})
                results[name] = "started"
            except (OSError, ValueError, KeyError, HTTPException):
                pass
    except (OSError, ValueError, KeyError, ModelError):
        pass
    finally:
        os.close(fd)
    return results


def start(profile):
    services = profile["services"]
    models = profile["models"]
    if not (services or models):
        return {"services": {}, "models": {}}
    if os.getenv("AZ_NO_DESKTOP_LAUNCH") == "1":
        return {"services": dict.fromkeys(services, "deferred"), "models": dict.fromkeys(models, "deferred")}
    started = {}
    try:
        with lock("session.lock"):
            if (config_dir() / "session.json").exists():
                raise ProfileError("busy")
            for service in SERVICES:
                if service in services:
                    try:
                        started[service] = start_service(service)
                    except (OSError, subprocess.TimeoutExpired):
                        started[service] = "unavailable"
            warmed = warm_models(models) if models else {}
    except ProfileError:
        return {"services": dict.fromkeys(services, "deferred"), "models": dict.fromkeys(models, "deferred")}
    return {"services": started, "models": warmed}


REQUESTS = {"enable": {"enabled"}, "switch": {"id"}, "create": {"profile"},
            "edit": {"id", "profile", "revision"}, "copy": {"id", "name"}, "delete": {"id", "revision"}}


def editable(profile):
    from executors import load as load_registry

    profile = validate(profile)
    if set(profile["order"]) - load_registry().keys():
        raise ProfileError("invalid")
    return profile


def action(command, data):
    if command == "list" and not data:
        return view(load())
    if command not in REQUESTS or data.keys() != REQUESTS[command]:
        raise ProfileError("invalid")
    with lock("profiles.lock"):
        document = load()
        custom = document["custom"].copy()
        selected, enabled = document["active"], document["enabled"]
        profiles = BUILTINS | custom
        ident = data.get("id")
        if "id" in data and (not isinstance(ident, str) or ident not in profiles):
            raise ProfileError("unknown")
        if "revision" in data and (type(data["revision"]) is not int or data["revision"] != document["revision"]):
            raise ProfileError("stale")
        apply = False
        if command == "enable":
            enabled = data["enabled"]
            if type(enabled) is not bool:
                raise ProfileError("invalid")
            if enabled:
                selected = selected or "minimal"
                apply = not document["enabled"]
        elif not enabled:
            raise ProfileError("disabled")
        elif command == "switch":
            selected, apply = ident, True
        elif command in ("create", "copy"):
            if len(custom) >= 50:
                raise ProfileError("limit")
            values = data["profile"] if command == "create" else profiles[ident] | {"name": data["name"]}
            custom[uuid4().hex] = editable(values) if command == "create" else validate(values)
        elif ident not in custom:
            raise ProfileError("built_in")
        elif command == "edit":
            custom[ident] = editable(data["profile"])
            apply = selected == ident
        else:
            del custom[ident]
            if selected == ident:
                selected = "minimal"
        document = {"enabled": enabled, "active": selected, "custom": custom,
                    "revision": document["revision"] + 1}
        save(document)
        result = view(document)
        if apply:
            result["launch"] = start((BUILTINS | custom)[selected])
        return result


def main():
    args = [arg for arg in sys.argv[1:] if arg != "--json"]
    command = "list" if not args else args[0] if len(args) == 1 else ""
    try:
        if command not in ("list", *REQUESTS):
            raise ProfileError("invalid")
        data = {} if command == "list" or sys.stdin.isatty() else json.loads(sys.stdin.read(65537))
        if not isinstance(data, dict):
            raise ProfileError("invalid")
        result = action(command, data)
    except ProfileError as error:
        print(json.dumps({"error": str(error)}))
        return 2
    except (ValueError, OSError):
        print(json.dumps({"error": "storage"}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
