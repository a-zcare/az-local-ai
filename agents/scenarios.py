#!/usr/bin/env python3
"""Saved scenarios: ordered stages with executor, fallback, switch rules and confirmations.

Built-in scenarios ship in ``agents/scenarios/*.yaml``; saved ones live in
``RUNNER_HOME/scenarios/*.yaml`` and take precedence by name. Running a
scenario builds a plan (one task per stage, each waiting for the previous one)
that goes through the same confirmation as ``az-agents plan``.
"""
import os
from pathlib import Path
import re

import executors
import handoff
import miniyaml
import planner

BUILTIN = Path(__file__).resolve().parent / "scenarios"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def user_dir(root):
    return Path(root) / "scenarios"


def validate(data, name=None):
    if not isinstance(data, dict):
        raise ValueError("scenario must be a mapping")
    ident = data.get("name") or name
    if not isinstance(ident, str) or not NAME.match(ident):
        raise ValueError("scenario name must be kebab-case")
    stages = data.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ValueError(f"{ident}: stages must be a non-empty list")
    registry = executors.load()
    seen = set()
    for index, stage in enumerate(stages, 1):
        where = f"{ident} stage {index}"
        if not isinstance(stage, dict):
            raise ValueError(f"{where}: stage must be a mapping")
        unknown = set(stage) - {"id", "title", "role", "executor", "fallback", "switch_on",
                                "timeout_min", "confirm", "prompt", "acceptance", "verify",
                                "critical", "priority", "saved_role", "saved_format", "role_rules", "format_rules"}
        if unknown:
            raise ValueError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
        sid = stage.get("id")
        if not isinstance(sid, str) or not planner.TASK_ID.match(sid) or sid in seen:
            raise ValueError(f"{where}: id must be unique kebab-case")
        seen.add(sid)
        if stage.get("role") not in executors.ROLES:
            raise ValueError(f"{where}: role must be one of {', '.join(executors.ROLES)}")
        for key in ("executor",):
            value = stage.get(key, "auto")
            if value != "auto" and value not in registry:
                raise ValueError(f"{where}: unknown executor {value}")
        fallback = stage.get("fallback", [])
        fallback = [fallback] if isinstance(fallback, str) else fallback
        if not isinstance(fallback, list) or any(item not in registry for item in fallback):
            raise ValueError(f"{where}: fallback must name registry executors")
        switch = stage.get("switch_on", [])
        switch = [switch] if isinstance(switch, str) else switch
        if not isinstance(switch, list):
            raise ValueError(f"{where}: switch_on must be a list")
        handoff.parse_rules(",".join(str(item) for item in switch))
        timeout = stage.get("timeout_min")
        if timeout is not None and (not isinstance(timeout, int) or not 1 <= timeout <= 1440):
            raise ValueError(f"{where}: timeout_min must be 1..1440")
        for key, limit in (("saved_role", 36), ("saved_format", 36), ("role_rules", 12000), ("format_rules", 8000)):
            value = stage.get(key, "")
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"{where}: invalid {key}")
        confirm = stage.get("confirm")
        if confirm is not None and (not isinstance(confirm, str) or not confirm.strip()):
            raise ValueError(f"{where}: confirm must be a question")
    return {**data, "name": ident}


def load(root, name):
    if not NAME.match(name or ""):
        raise ValueError("invalid scenario name")
    for directory in (user_dir(root), BUILTIN):
        path = directory / f"{name}.yaml"
        if path.is_file():
            return validate(miniyaml.loads(path.read_text(encoding="utf-8")), name), path
    raise ValueError(f"scenario {name} not found")


def listing(root):
    found = {}
    for directory, origin in ((BUILTIN, "builtin"), (user_dir(root), "saved")):
        for path in sorted(directory.glob("*.yaml")):
            try:
                data = validate(miniyaml.loads(path.read_text(encoding="utf-8")), path.stem)
            except ValueError as error:
                found[path.stem] = {"name": path.stem, "origin": origin, "error": str(error)}
                continue
            found[path.stem] = {"name": path.stem, "origin": origin, "title": data.get("title", ""),
                                "stages": [stage["id"] for stage in data["stages"]]}
    return [found[name] for name in sorted(found)]


def save(root, name, source_text):
    data = validate(miniyaml.loads(source_text), name)
    data["name"] = name
    directory = user_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{name}.yaml"
    temp = target.with_name(f".{target.name}.{os.getpid()}")
    temp.write_text(miniyaml.dumps(data), encoding="utf-8")
    temp.replace(target)
    return target


def to_plan(data, request):
    tasks = []
    previous = None
    for stage in data["stages"]:
        fallback = stage.get("fallback", [])
        switch = stage.get("switch_on", [])
        acceptance = stage.get("acceptance") or [f"Stage {stage['id']} result is written and checked."]
        prompt = "\n\n".join(stage[key].strip() for key in ("prompt", "role_rules", "format_rules")
                           if stage.get(key))
        tasks.append({
            "id": stage["id"], "title": stage.get("title") or stage["id"],
            "prompt": (f"Scenario «{data.get('title', data['name'])}», stage {stage['id']}.\n\n"
                       f"Request:\n{request.strip()}\n\n{prompt}").strip(),
            "priority": stage.get("priority", 3), "role": stage["role"],
            "executor": stage.get("executor", "auto"),
            "fallback": [fallback] if isinstance(fallback, str) else list(fallback),
            "depends_on": [previous] if previous else [], "critical": bool(stage.get("critical")),
            "acceptance": [acceptance] if isinstance(acceptance, str) else acceptance,
            "verify": stage.get("verify") or "", "confirm": stage.get("confirm") or "",
            "stage": stage["id"],
            "handoff_on": ",".join(str(item) for item in ([switch] if isinstance(switch, str) else switch)),
            "timeout_min": stage.get("timeout_min") or "",
        })
        previous = stage["id"]
    return {"title": f"{data.get('title', data['name'])}: {request.strip().splitlines()[0][:60]}",
            "tasks": tasks, "planner": f"scenario:{data['name']}"}
