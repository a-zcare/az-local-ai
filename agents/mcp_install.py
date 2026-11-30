"""Register the local launcher in Claude Code and Codex user configuration."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

from schedule import atomic_text, locked

SERVER = "az-ai-center"


def registration(root):
    current = root.parent / "current"
    if (root / ".az-center-web-runtime").is_file() and current.resolve() == root:
        root = current
    return ["env", f"AZ_CENTER_ROOT={root}", "bash", str(root / "agents/az-agents.sh"), "mcp"]


def claude_config(text, command):
    config = json.loads(text) if text else {}
    servers = config.setdefault("mcpServers", {})
    entry = {"type": "stdio", "command": command[0], "args": command[1:]}
    existing = servers.get(SERVER)
    if existing == entry:
        return text
    if existing is not None:
        raise ValueError("Claude Code already has a different az-ai-center entry.")
    servers[SERVER] = entry
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


def codex_config(text, command):
    try:
        import tomllib
    except ImportError:
        # On Python 3.10 use the client's TOML editor in a private scratch home.
        with tempfile.TemporaryDirectory() as scratch:
            config = Path(scratch) / "config.toml"
            config.write_text(text, encoding="utf-8")
            env = os.environ | {"CODEX_HOME": scratch}
            listed = subprocess.run(["codex", "mcp", "list", "--json"], env=env, capture_output=True,
                                    text=True, stdin=subprocess.DEVNULL, timeout=15, check=True)
            existing = next((row for row in json.loads(listed.stdout) if row["name"] == SERVER), None)
            if existing:
                transport = existing.get("transport", {})
                if transport.get("command") == command[0] and transport.get("args") == command[1:]:
                    return text
                raise ValueError("Codex already has a different az-ai-center entry.")
            subprocess.run(["codex", "mcp", "add", SERVER, "--", *command], env=env, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=15, check=True)
            return config.read_text(encoding="utf-8")
    entry = {"command": command[0], "args": command[1:]}
    config = tomllib.loads(text)
    existing = config.get("mcp_servers", {}).get(SERVER)
    if existing == entry:
        return text
    if existing is not None:
        raise ValueError("Codex already has a different az-ai-center entry.")
    tail = "\n".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in entry.items())
    updated = f"{text.rstrip()}\n\n[mcp_servers.{SERVER}]\n{tail}\n"
    if tomllib.loads(updated)["mcp_servers"][SERVER] != entry:
        raise ValueError("Could not create a valid Codex configuration.")
    return updated


def install(target, root):
    home = Path.home()
    configs = {
        "claude": (home / ".claude.json", claude_config),
        "codex": (Path(os.getenv("CODEX_HOME") or home / ".codex").expanduser() / "config.toml", codex_config),
    }
    command = registration(root)
    state = Path(os.getenv("XDG_STATE_HOME", home / ".local/state"))
    result = {}
    with locked(state / "az-agents/mcp-install.lock"):
        changes = []
        for name in configs if target == "all" else (target,):
            path, update = configs[name]
            if path.is_symlink() or path.exists() and not path.is_file():
                raise ValueError("The client config must be a regular file.")
            previous = path.read_bytes() if path.exists() else None
            text = previous.decode("utf-8") if previous is not None else ""
            updated = update(text, command)
            result[name] = {"changed": updated != text}
            if updated != text:
                changes.append((name, path, previous, updated))
        # Back up every existing config before modifying any of them.
        for name, path, previous, _ in changes:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if previous is not None:
                backup = path.with_name(f"{path.name}.az-mcp-{uuid4().hex[:12]}.bak")
                atomic_text(backup, previous.decode("utf-8"))
                result[name]["backup"] = str(backup)
        written = []
        try:
            for name, path, previous, updated in changes:
                if path.is_symlink() or (path.read_bytes() if path.exists() else None) != previous:
                    raise ValueError("A client config changed. Retry the installation.")
                atomic_text(path, updated)
                written.append((path, previous, updated))
        except (OSError, ValueError):
            for path, previous, updated in reversed(written):
                if path.is_symlink() or path.read_bytes() != updated.encode("utf-8"):
                    continue
                if previous is None:
                    path.unlink()
                else:
                    atomic_text(path, previous.decode("utf-8"))
            raise
    return {"clients": result}
