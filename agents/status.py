#!/usr/bin/env python3
"""Aggregate AZ AI Center status as JSON: services, agents, runners, profile.

Used by `az-agents status --json` and the web launcher. Runner facts come from
`runner.py --status-json` for every runner home, so the runner stays the single
source of truth. Service checks use TCP and HTTP readiness on 127.0.0.1 without starting
services or loading models.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import fcntl
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

from models import job_status

HERE = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG = Path(os.getenv("XDG_CONFIG_HOME", HOME / ".config")) / "az-agents"

# Same ports as the classic window (launcher/windows/local-ai-center.ps1).
SERVICES = (
    ("ollama", "Ollama", 11434),
    ("open-webui", "Open WebUI", 3001),
    ("comfyui", "ComfyUI", 8190),
    ("litellm", "LiteLLM", 4000),
    ("mcp", "MCP", 8010),
    ("qdrant", "Qdrant", 6333),
    ("n8n", "n8n", 5678),
    ("searxng", "SearXNG", 8888),
)
SERVICE_HEALTH = {
    "ollama": "/api/tags", "open-webui": "/health", "comfyui": "/system_stats",
    "litellm": "/health/readiness", "mcp": "/docs", "qdrant": "/",
    "n8n": "/healthz", "searxng": "/",
}
AGENT_NAMES = {"claude": "Claude", "codex": "Codex GPT", "qwen": "Codex Qwen"}


def config_value(name, default=""):
    try:
        text = (CONFIG / "config").read_text(encoding="utf-8")
    except OSError:
        text = ""
    match = re.search(rf"^{name}=([^\s#]+)", text, re.M)
    return os.getenv(name) or (match.group(1) if match else default)


def runner_homes():
    """RUNNER_HOMES (colon-separated) or RUNNER_HOME, ~/az-runner and ~/az-runner-* queues."""
    explicit = config_value("RUNNER_HOMES")
    if explicit:
        homes = [Path(part).expanduser() for part in explicit.split(":") if part]
    else:
        primary = Path(os.getenv("RUNNER_HOME", HOME / "az-runner")).expanduser()
        homes = [primary, HOME / "az-runner", *sorted(HOME.glob("az-runner-*"))]
    seen, result = set(), []
    for home in homes:
        resolved = home.resolve()
        if resolved in seen or not (resolved / "state").is_dir():
            continue
        seen.add(resolved)
        result.append(resolved)
    return result


def port_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def service_state(port, endpoint):
    if not port_open(port):
        return "down"
    connection = HTTPConnection("127.0.0.1", port, timeout=0.9)
    try:
        connection.request("GET", endpoint)
        if 200 <= connection.getresponse().status < 300:
            return "ready"
    except (OSError, HTTPException):
        pass
    finally:
        connection.close()
    return "waiting"


def aider_open():
    try:
        with (CONFIG / "aider.lock").open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def runner_snapshot(home):
    env = dict(os.environ, RUNNER_HOME=str(home))
    try:
        out = subprocess.run([sys.executable, str(HERE / "runner.py"), "--status-json"], env=env,
                             capture_output=True, text=True, timeout=15, check=True).stdout
        return json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return {"home": str(home), "error": type(error).__name__}


def runner_summary(data):
    current = data.get("current") or {}
    last = current.get("last") if current.get("status") == "stopped" else None
    job = last if isinstance(last, dict) else current
    status = "error" if "error" in data else current.get("status", "unknown")
    if status != "error" and data.get("paused"):
        status = "paused" if status != "running" else "pausing"
    queue = data.get("queue") or {}
    return {
        "home": data.get("home"),
        "name": Path(data.get("home") or "?").name,
        "status": status,
        "paused": bool(data.get("paused")),
        "task": job.get("task") if current.get("status") != "stopped" else None,
        "agent": job.get("agent") if status in ("running", "pausing") else None,
        "attempt": job.get("attempt") if status in ("running", "pausing") else None,
        "started_at": job.get("started_at") if status in ("running", "pausing") else None,
        "project": Path(job["project"]).name if status in ("running", "pausing") and job.get("project") else None,
        "holds": job.get("holds") or {},
        "counts": {name: len(queue.get(name) or []) for name in ("pending", "done", "failed")},
    }


def collect():
    homes = runner_homes()
    with ThreadPoolExecutor(max_workers=len(SERVICES) + len(homes) or 1) as pool:
        probes = {key: pool.submit(service_state, port, SERVICE_HEALTH[key]) for key, _, port in SERVICES}
        snapshots = [pool.submit(runner_snapshot, home) for home in homes]
        services = []
        for key, name, port in SERVICES:
            state = probes[key].result()
            services.append({"id": key, "name": name, "port": port, "up": state != "down", "state": state})
        runners = [future.result() for future in snapshots]
    # Agent limits live in the primary runner state (shared with az-agents).
    agents = []
    primary = next((data for data in runners if "agents" in data), None)
    for item in (primary or {}).get("agents", []):
        agent = dict(item, name=AGENT_NAMES.get(item["id"], item.get("name", item["id"])))
        for data in runners:  # an agent busy in any runner is shown as running
            current = data.get("current") or {}
            if data.get("active") and current.get("status") == "running" and current.get("agent") == item["id"]:
                agent["state"] = "running"
        agents.append(agent)
    return {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "services": services,
        "agents": agents,
        "runners": [runner_summary(data) for data in runners],
        "aider_open": aider_open(),
        "model_job": job_status(),
        "local_ai": config_value("LOCAL_AI", "off"),
        # Profiles arrive with task 26 and are off by default.
        "profile": {"enabled": config_value("PROFILES", "off") == "on",
                    "active": config_value("PROFILE") or None},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print JSON (default)")
    parser.add_argument("--runner-homes", action="store_true", help="print runner homes, one per line")
    args = parser.parse_args()
    if args.runner_homes:
        print("\n".join(map(str, runner_homes())))
        return 0
    print(json.dumps(collect(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
