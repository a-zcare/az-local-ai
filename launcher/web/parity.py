"""Allowlisted classic launcher actions exposed by the authenticated web API."""
import os
from pathlib import Path
import re
import subprocess
import time

import desktop
from status import (SERVICES, SERVICE_HEALTH, config_value, runner_homes, runner_snapshot,
                    service_state)

STACK = {
    "start", "all", "restart", "stop", "only-ollama", "status", "logs",
    "only-chat", "images-async", "images-stop", "only-n8n", "only-search", "only-qdrant",
    "only-litellm", "only-mcp",
}
APPS = {
    "only-chat": "open-webui", "images-async": "comfyui", "only-n8n": "n8n",
    "only-search": "searxng", "only-qdrant": "qdrant", "only-litellm": "litellm", "only-mcp": "mcp",
}
AGENTS = ("claude", "codex", "qwen")
SETTINGS = ("CLAUDE_ENABLED", "CODEX_ENABLED", "AUTO_SWITCH", "AGENT_ORDER")
SKILL_ACTIONS = {
    "sources": (), "status": (), "migrate": (), "enable": (), "disable": (),
    "add-folder": ("name", "path"), "add-git": ("name", "git", "ref"),
    "remove-source": ("name",), "update-source": ("name",), "rollback": ("name",),
    "enable-source": ("name",), "disable-source": ("name",), "license": ("name",),
    "custom": ("skill", "dir"), "remove-custom": ("skill",),
    "select": ("provider", "skill", "project"), "preview": ("provider", "project"),
}


def field(data, name, *, empty=False):
    value = data.get(name)
    if not isinstance(value, str) or len(value) > 4096 or any(ord(char) < 32 for char in value):
        raise ValueError(f"Invalid {name}.")
    if not empty and not value:
        raise ValueError(f"Missing {name}.")
    return value


def project_file(config):
    return config / "web-project"


def project(config):
    try:
        return project_file(config).read_text(encoding="utf-8").rstrip("\n")
    except FileNotFoundError:
        return "~"


def preferences(config):
    return {
        "project": project(config),
        "windows": bool(desktop.WSL),
        "settings": {key: config_value(key, ",".join(AGENTS) if key == "AGENT_ORDER" else "on")
                     for key in SETTINGS},
    }


def output(rc=0, out="", err="", **extra):
    return (200 if rc == 0 else 502), {
        "ok": rc == 0,
        "output": "\n".join(part for part in (out.strip(), err.strip()) if part)[-64000:],
        **extra,
    }


def stack_action(data, run):
    action = field(data, "action")
    if action not in STACK:
        raise ValueError("Unknown stack action.")
    rc, out, err = run("stack", action, timeout=240)
    app = APPS.get(action)
    if rc == 0 and app:
        # Let the web UI know when it can open the application. The endpoint
        # and port are fixed locally, so responses cannot supply a redirect.
        port = next(port for key, _, port in SERVICES if key == app)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if service_state(port, SERVICE_HEALTH[app]) == "ready":
                break
            time.sleep(1)
        else:
            return output(1, out, "Service started but did not become ready. Check Server Logs.")
    return output(rc, out, err)


def skill_action(data, run):
    action = field(data, "action")
    if action not in SKILL_ACTIONS:
        raise ValueError("Unknown Agent Kit action.")
    command = ["skills", "add-source" if action in ("add-folder", "add-git") else action]
    for name in SKILL_ACTIONS[action]:
        value = field(data, name, empty=name == "project")
        if name in ("path", "dir", "project"):
            value = desktop.project_path(value)
        if name == "git" and not re.fullmatch(r"(?:https://|ssh://|git@[a-zA-Z0-9.-]+:)[^\s]+", value):
            raise ValueError("Use an HTTPS or SSH Git URL.")
        # Keep values, even those beginning with a dash, out of option parsing.
        command.append(f"--{name}={value}")
    if action in ("add-folder", "custom") and data.get("copy") is True:
        command.append("--copy")
    return output(*run(*command, timeout=180))


def runner_env(home):
    """Find the tmux session belonging to this queue, without attaching or starting it."""
    base = home.name
    fallback = "az" if base == "az-runner" else (
        "az-" + base.removeprefix("az-runner-") if base.startswith("az-runner-") else base
    )
    primary = Path(os.getenv("RUNNER_HOME", Path.home() / "az-runner")).expanduser().resolve()
    if home == primary:
        fallback = os.getenv("AZ_TMUX_SESSION", fallback)
    proc = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_pid}\t#{window_index}.#{pane_index}"],
                          capture_output=True, text=True, timeout=5)
    occupied = set()
    for line in proc.stdout.splitlines():
        session, pid, _ = line.split("\t", 2)
        occupied.add(session)
        try:
            values = (Path("/proc") / pid / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"RUNNER_HOME=" + os.fsencode(home) in values:
            return {"RUNNER_HOME": str(home), "AZ_TMUX_SESSION": session}
    if fallback in occupied:
        raise ValueError("The tmux session is already occupied.")
    if runner_snapshot(home).get("active"):
        raise ValueError("This active queue has no identifiable tmux session.")
    return {"RUNNER_HOME": str(home), "AZ_TMUX_SESSION": fallback}


def recent_log(path, lines):
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 64000))
            return "\n".join(stream.read(64000).decode("utf-8", errors="replace").splitlines()[-lines:])
    except FileNotFoundError:
        return ""


def runner_action(data, run, cli):
    home = next((path for path in runner_homes() if str(path) == data.get("runner")), None)
    if home is None:
        raise ValueError("Select an available runner.")
    action = field(data, "action")
    env = {"RUNNER_HOME": str(home)}
    if action == "details":
        rc, out, err = run("runner", "status", env=env)
        return output(rc, f"{out.rstrip()}\n\n{recent_log(home / 'logs/runner.log', 35)}", err,
                      queue=runner_snapshot(home).get("queue", {}))
    if action in ("open-pending", "open-logs"):
        desktop.open_folder(home / ("pending" if action == "open-pending" else "logs"))
        return output()
    if action == "retry":
        task = field(data, "task")
        if Path(task).name != task or task in (".", ".."):
            raise ValueError("Invalid task name.")
        return output(*run("runner", "retry", task, env=env))
    if action in ("pause", "stop"):
        return output(*run("runner", f"{action}-one", env=env))
    if action not in ("start", "resume", "detach"):
        raise ValueError("Unknown runner action.")
    env = runner_env(home)
    env["AZ_CENTER_ROOT"] = str(Path(__file__).resolve().parents[2])
    script = home / "start.sh"
    if not script.is_file():
        raise ValueError("The runner start script is missing.")
    if action == "start":
        desktop.launch([["env", *[f"{key}={value}" for key, value in env.items()], "bash", str(script)]],
                       str(home))
        return output()
    commands = [cli("runner", "resume-one"), ["bash", str(script), "--detach"]]
    if action == "resume":
        desktop.launch([["env", *[f"{key}={value}" for key, value in env.items()], *command]
                        for command in commands], str(home))
        return output()
    if action == "detach":
        rc, out, err = run("runner", "resume-one", env=env)
        if rc:
            return output(rc, out, err)
    result = subprocess.run(commands[-1], env=os.environ | env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=30)
    return output(result.returncode, result.stdout, result.stderr)


def dispatch(group, data, run, cli, config, write, log_file):
    action = field(data, "action")
    if group == "stack":
        return stack_action(data, run)
    if group == "skills":
        return skill_action(data, run)
    if group == "runner":
        return runner_action(data, run, cli)
    if group == "desktop":
        if action == "select-folder":
            selected = desktop.choose_folder()
            return output(folder=desktop.project_path(selected) if selected else None, canceled=not selected)
        if action in ("project", "folder"):
            value = desktop.choose_folder() if action == "folder" else field(data, "path", empty=True)
            if action == "folder" and not value:
                return output(project=project(config), canceled=True)
            folder = desktop.project_path(value)
            write(project_file(config), folder + "\n")
            return output(project=folder)
        if action in ("status", "on", "off"):
            return output(startup=desktop.startup(action))
        if action == "launcher-log":
            return output(out=recent_log(log_file, 100))
    if group == "accounts" and action in ("limits", "probe"):
        return output(*run("limits", *(("--probe",) if action == "probe" else ())))
    if group == "agent":
        if action == "local" and data.get("value") in ("on", "off"):
            return output(*run("local", data["value"], "--keep-services"))
        if action == "setting":
            key, value = field(data, "key"), field(data, "value")
            if key not in SETTINGS:
                raise ValueError("Unknown agent setting.")
            if key == "AGENT_ORDER":
                value = ",".join(part.strip() for part in value.split(","))
                if not re.fullmatch(r"(?:claude|codex|qwen)(?:,(?:claude|codex|qwen)){0,2}", value):
                    raise ValueError("Use a comma-separated list of claude, codex and qwen.")
            elif value not in ("on", "off"):
                raise ValueError("Select on or off.")
            return output(*run("setting", key, value))
        if action == "registered":
            ident = field(data, "id")
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", ident) or ident in ("auto", "script"):
                raise ValueError("Invalid agent ID.")
            folder = desktop.project_path(field(data, "path", empty=True))
            desktop.launch([cli("run", ident, "--safe", "--dir", folder)], folder)
            write(project_file(config), folder + "\n")
            return output(project=folder)
        if action in (*AGENTS, "auto", "aider", "continue"):
            folder = desktop.project_path(field(data, "path", empty=True))
            args = ["--full" if data.get("full") is True else "--safe", "--dir", folder]
            if action == "auto" and data.get("local") is True:
                args.append("--local-ok")
            if action == "continue":
                commands = [cli("skills", "apply-continue"), ["code", "."]]
            elif action == "aider":
                commands = [cli("aider", "--dir", folder)]
            else:
                commands = [cli("auto", *args) if action == "auto" else cli("run", action, *args)]
            desktop.launch(commands, folder, aider=action == "aider")
            write(project_file(config), folder + "\n")
            return output(project=folder)
    raise ValueError("Unknown launcher action.")
