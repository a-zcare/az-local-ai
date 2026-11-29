#!/usr/bin/env python3
"""Select reviewed AI-TEACHER instructions from a separate local Git checkout."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/skills.json"
FORMATS = {
    "claude": "prompt", "codex": "prompt", "qwen": "prompt", "ollama": "prompt",
    "aider": "markdown", "continue": "continue",
}
SKILL = re.compile(r"[a-z0-9][a-z0-9-]*")
TREE = re.compile(r"\.agents/skills/([a-z0-9-]+)/SKILL\.md")
AUTO = {"architecture": "az-architecture", "development": "az-delivery",
        "testing": "az-testing", "documentation": "az-docs"}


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


def render(provider, project, category="", names=None, adapter=None):
    data = config()
    if not data["enabled"] and names is None:
        return ""
    mode = adapter or FORMATS.get(provider)
    if mode not in set(FORMATS.values()):
        raise ValueError(f"Unsupported adapter for {provider}")
    if names is None:
        names = data["projects"].get(str(Path(project).expanduser().resolve()), {}).get(provider)
        if names is None:
            return ""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "update", "remove", "enable", "disable",
                                          "rollback", "status", "select", "preview", "custom", "license"))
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
            versions.clear()
            data["enabled"] = False
        elif args.action in ("enable", "disable"):
            data["enabled"] = args.action == "enable"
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
        elif args.action == "select":
            if args.skill != ["auto"]:
                render(args.provider, args.project, names=args.skill or [], adapter=args.adapter)
            data["projects"].setdefault(str(args.project.expanduser().resolve()), {})[args.provider] = args.skill or []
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
