#!/usr/bin/env python3
"""Select reviewed AI-TEACHER instructions from a separate local Git checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/skills.json"
FORMATS = {
    "claude": "prompt", "codex": "prompt", "qwen": "prompt", "ollama": "prompt",
    "aider": "markdown", "continue": "continue",
}
SKILL = re.compile(r"[a-z0-9][a-z0-9-]*")
TREE = re.compile(r"\.agents/skills/([a-z0-9-]+)/SKILL\.md")
AUTO = {"architecture": "az-architecture", "development": "az-delivery",
        "testing": "az-testing", "documentation": "az-docs", "routine": "az-delivery"}


def config():
    if not CONFIG.exists():
        return {"enabled": False, "versions": [], "projects": {}, "custom": {}}
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save(data):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG.parent, delete=False) as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    Path(out.name).replace(CONFIG)


def git(source, *args):
    return subprocess.check_output(["git", "-C", str(source), *args], text=True, stderr=subprocess.PIPE)


def catalog(version):
    directory, revision = version
    listing = git(directory, "ls-tree", "-r", revision, "--", ".agents/skills")
    result = {}
    for line in listing.splitlines():
        metadata, _, path = line.partition("\t")
        match = TREE.fullmatch(path)
        if match and metadata.startswith("100644 blob "):
            result[match[1]] = path
    return result


def render(provider, project, category="", names=None, adapter=None, automatic=False):
    data = config()
    if not data["enabled"] and names is None:
        return ""
    mode = adapter or data.get("adapters", {}).get(provider) or FORMATS.get(provider)
    if mode not in set(FORMATS.values()):
        raise ValueError(f"Unsupported adapter for {provider}")
    if names is None:
        names = data["projects"].get(str(Path(project).expanduser().resolve()), {}).get(provider)
        if names is None:
            names = ["auto"] if automatic and data["versions"] else []
        if names == ["auto"]:
            names = [AUTO[category]] if category in AUTO else []
    version = data["versions"][-1] if data["versions"] else None
    instructions = []
    for name in dict.fromkeys(names):
        if name in data["custom"]:
            file, license_file = map(Path, data["custom"][name])
            if not license_file.is_file() or not license_file.stat().st_size:
                raise ValueError(f"License missing for {name}")
            body = file.read_text(encoding="utf-8")
        else:
            path = catalog(version).get(name) if version else None
            if not path:
                raise ValueError(f"Skill unavailable: {name}")
            directory, revision = version
            body = git(directory, "show", f"{revision}:{path}")
        _, front, content = body.split("---", 2)
        if not re.search(rf"^name:\s*{re.escape(name)}\s*$", front, re.M):
            raise ValueError(f"Skill name mismatch: {name}")
        instructions.append(f"## {name}\n\n{content.strip()}")
    result = "\n\n".join(instructions)
    if result and mode == "continue":
        return "---\nname: AZ Agent Kit\nalwaysApply: true\n---\n\n" + result
    return result


def continue_rule(data, project, instructions):
    project = project.expanduser().resolve()
    if not project.is_dir():
        raise ValueError("Continue requires an existing project directory")
    target = project / ".continue/rules/az-agent-kit.md"
    if target.resolve() != target:
        raise ValueError(f"Symbolic links are unsupported for {target}")
    managed = data.setdefault("continue_rules", {})
    key = str(project)
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != managed.get(key):
        if not instructions and key not in managed:
            return
        raise ValueError(f"Continue rule has local changes: {target}")
    if instructions:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
            body = instructions.encode("utf-8")
            out.write(body)
        Path(out.name).replace(target)
        managed[key] = hashlib.sha256(body).hexdigest()
    else:
        target.unlink(missing_ok=True)
        managed.pop(key, None)


def clear_continue_rules(data):
    for project in list(data.get("continue_rules", {})):
        try:
            continue_rule(data, Path(project), "")
        except ValueError as error:
            print(f"Kept local rule: {error}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "update", "remove", "enable", "disable",
                                          "rollback", "status", "select", "preview", "custom", "license", "apply-continue"))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--provider", default="codex")
    parser.add_argument("--adapter", choices=sorted(set(FORMATS.values())))
    parser.add_argument("--category", choices=sorted(AUTO), default="")
    parser.add_argument("--skill", action="append")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--license-file", type=Path)
    args = parser.parse_args()
    data = config()
    versions = data["versions"]
    try:
        if args.action in ("install", "update"):
            if args.action == "install" and versions:
                raise ValueError("Already installed. Use update.")
            source = str(args.source.resolve()) if args.source else (versions[-1][0] if versions else None)
            if not source:
                raise ValueError("Supply --source for the separate local checkout")
            sha = git(source, "rev-parse", "--verify", "--end-of-options", args.revision + "^{commit}").strip()
            version = [source, sha]
            if not catalog(version) or not git(source, "show", f"{sha}:LICENSE").strip():
                raise ValueError("The revision needs a skill catalog and license")
            if not versions or version != versions[-1]:
                versions.append(version)
        elif args.action == "rollback":
            if len(versions) < 2:
                raise ValueError("No prior revision")
            versions.pop()
        elif args.action == "remove":
            clear_continue_rules(data)
            versions.clear()
            data["enabled"] = False
        elif args.action in ("enable", "disable"):
            data["enabled"] = args.action == "enable"
            if not data["enabled"]:
                clear_continue_rules(data)
        elif args.action == "status":
            print(json.dumps(data | {"available": sorted(catalog(versions[-1])) if versions else [],
                                     "adapters": FORMATS}, indent=2, ensure_ascii=False))
            return
        elif args.action == "license":
            if not versions:
                raise ValueError("No installed AI-TEACHER revision")
            source, sha = versions[-1]
            print(git(source, "show", f"{sha}:LICENSE"), end="")
            return
        elif args.action == "preview":
            print(render(args.provider, args.project, args.category, args.skill, args.adapter))
            return
        elif args.action == "apply-continue":
            continue_rule(data, args.project, render("continue", args.project, args.category))
        elif args.action == "select":
            adapter = args.adapter or data.get("adapters", {}).get(args.provider) or FORMATS.get(args.provider)
            if adapter is None:
                raise ValueError(f"Specify an adapter for {args.provider}")
            if args.skill != ["auto"]:
                render(args.provider, args.project, names=args.skill or [], adapter=adapter)
            data["projects"].setdefault(str(args.project.expanduser().resolve()), {})[args.provider] = args.skill or []
            if args.adapter:
                data.setdefault("adapters", {})[args.provider] = adapter
        elif args.action == "custom":
            if not (args.skill and len(args.skill) == 1 and SKILL.fullmatch(args.skill[0])
                    and args.file and args.file.is_file() and args.license_file
                    and args.license_file.is_file() and args.license_file.stat().st_size):
                raise ValueError("Supply one valid --skill, --file and --license-file")
            if versions and args.skill[0] in catalog(versions[-1]):
                raise ValueError("Custom skill conflicts with a kit skill")
            data["custom"][args.skill[0]] = [str(args.file.resolve()), str(args.license_file.resolve())]
        save(data)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
