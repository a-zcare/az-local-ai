"""Validation for launcher preferences and reusable task definitions."""
import json
import re

from library_defaults import defaults
from profiles import REQUIRED, SECTIONS, active_profile
FEATURES = ("popouts", "runnerPause", "sessionControls")
UI_DEFAULTS = {
    "lang": "en", "theme": "dark", "scale": 1.0,
    "sections": dict.fromkeys(SECTIONS, True),
    "features": dict.fromkeys(FEATURES, True),
    "defaults": {"folder": "", "permissions": "safe"},
}
LIBRARY_FIELDS = {
    "roles": {"name": 120, "description": 2000, "rules": 8000, "format": 36, "skills": None},
    "templates": {"name": 120, "description": 2000, "prompt": 8000, "role": 36, "format": 36},
    "formats": {"name": 120, "instructions": 8000},
}
TEMPLATE_CHOICES = {"roles", "skills", "agents", "formats"}
TEMPLATE_TEXT = {"goal": 6000, "title": 160, "executor_role": 32}
ID = re.compile(r"[a-zA-Z0-9_-]{1,36}")


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def validate_ui(patch, partial=False):
    clean = {}
    for key, value in patch.items():
        if key == "lang" and value in ("en", "ru"):
            clean[key] = value
        elif key == "theme" and value in ("dark", "light", "system"):
            clean[key] = value
        elif key == "scale" and isinstance(value, (int, float)) and not isinstance(value, bool) and 0.8 <= value <= 1.6:
            clean[key] = round(float(value), 2)
        elif key in ("sections", "features") and isinstance(value, dict) and all(
                name in UI_DEFAULTS[key] and isinstance(flag, bool) for name, flag in value.items()):
            clean[key] = dict(value)
            if key == "sections":
                clean[key].update(dict.fromkeys(REQUIRED, True))
        elif key == "defaults" and isinstance(value, dict) and set(value) <= {"folder", "permissions"}:
            folder = value.get("folder", "")
            if (not isinstance(folder, str) or len(folder) > 4096 or any(ord(c) < 32 for c in folder)
                    or value.get("permissions", "safe") not in ("safe", "full")):
                raise ValueError("Invalid launcher defaults.")
            clean[key] = dict(value)
        elif not partial:
            raise ValueError(f"Invalid setting: {key}")
    return clean


def merge_ui(data, patch):
    return {key: data[key] | patch.get(key, {}) if isinstance(data[key], dict) else patch.get(key, data[key])
            for key in data}


def load_ui(path):
    try:
        stored = read_json(path)
        accepted = {}
        for key, value in stored.items():
            try:
                accepted.update(validate_ui({key: value}, partial=True))
            except ValueError:
                continue
        return merge_ui(UI_DEFAULTS, accepted)
    except (OSError, ValueError):
        return UI_DEFAULTS


def effective_ui(path):
    ui = load_ui(path)
    profile = active_profile()
    if profile:
        return ui | {"sections": {name: shown and name in profile["sections"]
                                  for name, shown in ui["sections"].items()}}
    return ui


def load_library(path):
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        stored = {}
    if not isinstance(stored, dict):
        raise ValueError("Invalid roles.json.")
    library = {key: stored.get(key, []) for key in LIBRARY_FIELDS}
    revision = stored.get("revision", 0)
    if (type(revision) is not int or any(not isinstance(items, list)
            or any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                   or not ID.fullmatch(item["id"]) or not {"id", *LIBRARY_FIELDS[key]} <= item.keys()
                   for item in items) for key, items in library.items())):
        raise ValueError("Invalid roles.json.")
    return library | {"revision": revision}


def with_defaults(current, reset=False):
    for key, standards in defaults().items():
        entries = {item["id"]: item for item in current[key]}
        for item in standards:
            previous = entries.get(item["id"])
            if previous is None or (reset and previous.get("builtin") is True):
                entries[item["id"]] = item
        current = current | {key: list(entries.values())}
    return current


def edit_library(current, patch):
    if patch.get("reset") is True and patch.keys() == {"revision", "reset"}:
        return with_defaults(current, reset=True) | {"revision": current["revision"] + 1}
    collection = patch.get("collection")
    if not isinstance(collection, str) or collection not in LIBRARY_FIELDS:
        raise ValueError("Unknown settings collection.")
    if not isinstance(patch.get("id"), str) or not ID.fullmatch(patch["id"]):
        raise ValueError("Invalid item ID.")
    item_id = patch["id"]
    values = patch.get("values")
    entries = {entry["id"]: entry for entry in current[collection]}
    existing = entries.get(item_id, {})
    if values is None:
        if existing.get("builtin") is True:
            raise ValueError("Restore built-in items with the reset button.")
        entries.pop(item_id, None)
    else:
        fields = LIBRARY_FIELDS[collection]
        optional = {"runner", "agent"} if collection == "templates" else set()
        if not isinstance(values, dict) or not set(fields) <= set(values) <= set(fields) | optional:
            raise ValueError("Invalid item fields.")
        if "agent" in values and (not isinstance(values["agent"], str)
                                  or (values["agent"] and not ID.fullmatch(values["agent"]))):
            raise ValueError("Invalid agent.")
        runner = values.get("runner", existing.get("runner"))
        if collection == "templates" and runner is not None:
            validate_template_runner(runner)
            values = values | {"runner": runner}
        for key, limit in fields.items():
            value = values[key]
            if key == "skills":
                if (not isinstance(value, list) or len(value) > 100
                        or any(not isinstance(skill, str) or not skill or len(skill) > 120 for skill in value)):
                    raise ValueError("Invalid skills.")
            elif not isinstance(value, str) or len(value) > limit or (key == "name" and not value.strip()):
                raise ValueError(f"Invalid {key}.")
        if len(entries) >= 100 and item_id not in entries:
            raise ValueError("This collection is full.")
        updated = existing | {"id": item_id, **values}
        if patch.get("lang") == "ru" and existing.get("builtin") is True:
            localized = {"name", "description", "prompt", "rules", "instructions"} & values.keys()
            updated.update({key: existing[key] for key in localized})
            updated["ru"] = existing.get("ru", {}) | {key: values[key] for key in localized}
        if "runner" in values and values["runner"] != existing.get("runner") and updated.get("ru"):
            updated["ru"] = {key: value for key, value in updated["ru"].items() if key != "runner"}
        entries[item_id] = updated
    edited = current | {collection: list(entries.values()), "revision": current["revision"] + 1}
    formats = {"", *(item["id"] for item in edited["formats"])}
    roles = {"", *(item["id"] for item in edited["roles"])}
    if (any(item["format"] not in formats for item in edited["roles"] + edited["templates"])
            or any(item["role"] not in roles for item in edited["templates"])):
        raise ValueError("A role or template still references this item, or the selected reference is unavailable.")
    return edited


def validate_template_runner(data):
    if not isinstance(data, dict) or not data.keys() <= TEMPLATE_CHOICES | TEMPLATE_TEXT.keys():
        raise ValueError("Invalid Runner template.")
    for key, value in data.items():
        if key in TEMPLATE_CHOICES:
            if (not isinstance(value, list) or len(value) > 100
                    or any(not isinstance(item, str) or len(item) > 120 for item in value)):
                raise ValueError(f"Invalid template {key}.")
        elif not isinstance(value, str) or len(value) > TEMPLATE_TEXT[key]:
            raise ValueError(f"Invalid template {key}.")
