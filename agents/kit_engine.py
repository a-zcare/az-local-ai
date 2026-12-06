#!/usr/bin/env python3
"""`az-agents kit ...`: run the AZ Agent Kit engine (azkit) from a local checkout.

The catalog itself is read by skill_kit.py as text only. The engine is Python
code, so it runs only from a checkout the user names explicitly:

    az-agents kit configure ~/work/az-agent-kit    # once
    az-agents kit route "review this change"
    az-agents kit profiles list

or with AZ_AGENT_KIT_HOME set for one shell. Git sources fetched by
`az-agents skills add-source` are never executed: a path inside the skill
source cache is refused. There is one CLI (az-agents); the kit does not
install a second one.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/kit-engine.json"
DATA = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "az-agents"
CACHES = (DATA / "kits", DATA / "custom")
USAGE = """usage: az-agents kit configure PATH | unconfigure | where | <azkit command> ...

Runs AZ Agent Kit's engine from a local checkout you choose. Examples:
  az-agents kit configure ~/work/az-agent-kit
  az-agents kit route "fix the failing login test" --explain
  az-agents kit context --skills az-review --level compact --report
  az-agents kit skills search security
  az-agents kit profiles resolve developer,designer
  az-agents kit providers list
  az-agents kit memory brief --project my-app
  az-agents kit skills evaluate az-review --provider mock --repeats 3
"""


class EngineError(Exception):
    pass


def check(path):
    """Return the resolved checkout if it is a usable engine, else raise EngineError."""
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raise EngineError("give an absolute path (or start with ~)")
    root = raw.resolve()
    for cache in CACHES:
        try:
            root.relative_to(cache.resolve())
        except ValueError:
            continue
        raise EngineError(f"{root} is inside the skill source cache ({cache}); "
                          "code from fetched sources is never run. Clone the kit separately and review it first.")
    script = root / "scripts" / "azkit.py"
    package = root / "azkit" / "__init__.py"
    if not script.is_file() or not package.is_file():
        raise EngineError(f"{root} is not an AZ Agent Kit checkout with the azkit engine (version 2.0 or later)")
    if hasattr(os, "getuid"):
        for item in (root, script, package):
            info = item.stat()
            if info.st_uid != os.getuid():
                raise EngineError(f"{item} is owned by another user")
            if info.st_mode & 0o002:
                raise EngineError(f"{item} is writable by everyone")
    return root


def configured():
    env = os.getenv("AZ_AGENT_KIT_HOME")
    if env:
        return env, "AZ_AGENT_KIT_HOME"
    if CONFIG.is_file():
        try:
            data = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise EngineError(f"{CONFIG} is not valid JSON; run `az-agents kit configure PATH` again") from None
        if data.get("path"):
            return data["path"], str(CONFIG)
    return None, None


def save(root):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps({"path": str(root)}, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(CONFIG)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        return 0 if args else 2
    try:
        if args[0] == "configure":
            if len(args) != 2:
                raise EngineError("usage: az-agents kit configure PATH")
            root = check(args[1])
            save(root)
            print(f"AZ Agent Kit engine: {root}")
            return 0
        if args[0] == "unconfigure":
            if CONFIG.exists():
                CONFIG.unlink()
            print("AZ Agent Kit engine is no longer configured")
            return 0
        path, origin = configured()
        if args[0] == "where":
            if not path:
                print("not configured (az-agents kit configure PATH, or set AZ_AGENT_KIT_HOME)")
                return 1
            print(json.dumps({"path": str(check(path)), "from": origin}))
            return 0
        if not path:
            raise EngineError("no engine configured. Clone https://github.com/a-zcare/az-agent-kit, review it, "
                              "then run `az-agents kit configure PATH` (or set AZ_AGENT_KIT_HOME)")
        root = check(path)
    except EngineError as exc:
        print(f"az-agents kit: {exc}", file=sys.stderr)
        return 2
    # The engine reads only its own checkout, ~/.config/az-agent-kit and its data folders.
    return subprocess.call([sys.executable, str(root / "scripts" / "azkit.py"), *args], cwd=os.getcwd())


if __name__ == "__main__":
    sys.exit(main())
