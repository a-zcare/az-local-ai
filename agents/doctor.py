#!/usr/bin/env python3
"""AZ AI Center Doctor: checks with plain explanations, safe fixes and a support report.

    az-agents doctor check                   all checks as JSON
    az-agents doctor fix FIX [--confirmed]   apply one fix (risky fixes need --confirmed)
    az-agents doctor report [--output DIR]   ZIP with diagnostics, secrets masked

Checks only read local state. They never contact the network and never start, stop or
change anything. A fix is looked up again in a fresh check before it runs, so repeating
a fix that is no longer needed reports "already-ok" and changes nothing.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import io
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import accounts  # noqa: E402
import executors  # noqa: E402
import setup_wizard  # noqa: E402
import status as stack_status  # noqa: E402

GIB = 1024 ** 3
DISK_PROBLEM = 5 * GIB
DISK_WARNING = 20 * GIB
MEMORY_TOTAL_WARNING = 8 * GIB
MEMORY_FREE_PROBLEM = 1 * GIB
VRAM_FULL = 0.9
LONG_TASK = 6 * 3600
LOG_WARNING = 1 * GIB
TOOLS = ("git", "gh", "python3", "tmux")
SETTINGS_FILES = ("agents.json", "ui.json", "secrets.env", "config")
JSON_FILES = ("agents.json", "ui.json")
FIX_ID = re.compile(r"(chmod-settings|start-ollama|start-runner|stop-runner|reinstall-shortcuts)"
                    r"(?::([A-Za-z0-9._-]{1,128}))?")
REPORT_LOG_LINES = 200
SHORTCUT_NAME = "AZ AI Center (new)"


class DoctorError(Exception):
    """JSON error code understood by the web launcher."""


def finding(check, code, state, fix=None, **values):
    return {"check": check, "id": code, "state": state, "vars": values, "fix": fix}


def open_fix(section):
    return {"id": f"open:{section}", "kind": "open", "section": section}


def config_dir():
    return executors.config_dir()


def center_root():
    return HERE.parent


def agents_cli():
    return str(HERE / "az-agents.sh")


# ---- probes (replaced by fixtures in tests) --------------------------------

def run(argv, timeout=10, env=None):
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                errors="replace", timeout=timeout,
                                env=(env or os.environ) | {"LC_ALL": "C", "NO_COLOR": "1"})
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return result.returncode, result.stdout


def which(name):
    return shutil.which(name)


def disk_usage(path):
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {"total": usage.total, "free": usage.free}


def meminfo():
    values = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            name, _, rest = line.partition(":")
            if rest.strip().endswith("kB"):
                values[name] = int(rest.split()[0]) * 1024
    except (OSError, ValueError):
        return None
    return values


def gpu_memory():
    """Total and used VRAM in MiB for each NVIDIA GPU, or None when nvidia-smi is missing."""
    tool = which("nvidia-smi") or ("/usr/lib/wsl/lib/nvidia-smi" if Path("/usr/lib/wsl/lib/nvidia-smi").is_file() else None)
    if not tool:
        return None
    code, out = run([tool, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"])
    if code != 0:
        return None
    gpus = []
    for line in out.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            gpus.append({"name": parts[0][:80], "total": int(parts[1]), "used": int(parts[2])})
    return gpus


def wsl_host():
    return setup_wizard.wsl_host()


def wsl_state():
    return setup_wizard.wsl_state()


def cli_status(ident):
    return accounts.cli_status(ident)


def ollama_status():
    return accounts.ollama_status()


def service_state(port, endpoint):
    return stack_status.service_state(port, endpoint)


def runner_homes():
    return stack_status.runner_homes()


def runner_snapshot(home):
    return stack_status.runner_snapshot(home)


def processes():
    """Runner main loops of this user: [{pid, home, started}] read from /proc."""
    result = []
    uid = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            argv = (entry / "cmdline").read_bytes().split(b"\0")[:-1]
            args = [part.decode(errors="replace") for part in argv]
            script = next((i for i, part in enumerate(args) if part.endswith("/runner.py")), None)
            if script is None or not Path(args[0]).name.startswith("python"):
                continue
            if any(part not in ("--full",) for part in args[script + 1:]):
                continue  # status probes and one-shot commands are not runner loops
            environ = (entry / "environ").read_bytes().split(b"\0")
            home = next((item[12:].decode(errors="replace") for item in environ
                         if item.startswith(b"RUNNER_HOME=")), str(Path.home() / "az-runner"))
            started = (entry / "stat").read_text().rsplit(")", 1)[1].split()[19]
            result.append({"pid": int(entry.name), "home": str(Path(home).expanduser().resolve()),
                           "started": int(started)})
        except (OSError, ValueError, IndexError):
            continue
    return result


def lock_holders(path):
    """PIDs holding a flock on path, from /proc/locks."""
    try:
        info = path.stat()
        rows = Path("/proc/locks").read_text().splitlines()
    except OSError:
        return set()
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    holders = set()
    for row in rows:
        parts = row.split()
        if len(parts) >= 6 and parts[1] == "FLOCK" and parts[5] == device and parts[4].isdigit():
            holders.add(int(parts[4]))
    return holders


def windows_dirs():
    """WSL paths of %LOCALAPPDATA% and %APPDATA%, or None when Windows commands are unavailable."""
    code, out = run(["cmd.exe", "/d", "/c", "echo %LOCALAPPDATA%^|%APPDATA%"], timeout=10)
    if code != 0 or "|" not in out:
        return None
    paths = []
    for value in out.strip().split("|"):
        converted = run(["wslpath", "-u", value.strip()], timeout=5)
        if converted[0] != 0 or not converted[1].strip():
            return None
        paths.append(Path(converted[1].strip()))
    return {"local": paths[0], "roaming": paths[1]}


def installation():
    import updates
    data = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    return updates.Installation(data / "az-ai-center/web").list()


def kit_config():
    import skill_kit
    return skill_kit.config(), skill_kit


# ---- checks ----------------------------------------------------------------

def check_wsl():
    if not wsl_host():
        return [finding("system", "linux", "ok", system=platform.system())]
    state, details = wsl_state()
    values = {"distro": details.get("distro") or os.getenv("WSL_DISTRO_NAME", ""),
              "windows": details.get("windows", ""), "generation": details.get("generation", "")}
    if state == "ready":
        return [finding("system", "wsl-ready", "ok", **values)]
    if state == "wsl1":
        return [finding("system", "wsl1", "problem", open_fix("setup"), **values)]
    if not values["windows"]:
        return [finding("system", "windows-interop", "warning", None, command="wsl --shutdown", **values)]
    return [finding("system", "wsl-unknown", "warning", open_fix("setup"), **values)]


def disk_finding(label, usage):
    if usage is None:
        return finding("system", "disk-unknown", "warning", None, drive=label)
    free, total = usage["free"], usage["total"]
    values = {"drive": label, "free_gb": round(free / GIB, 1), "total_gb": round(total / GIB, 1)}
    if free < DISK_PROBLEM:
        return finding("system", "disk-full", "problem", open_fix("models"), **values)
    if free < DISK_WARNING:
        return finding("system", "disk-low", "warning", open_fix("models"), **values)
    return finding("system", "disk-ok", "ok", **values)


def check_disks():
    rows = [disk_finding("WSL" if wsl_host() else "/", disk_usage("/"))]
    if wsl_host() and Path("/mnt/c").is_dir():
        rows.append(disk_finding("C:", disk_usage("/mnt/c")))
    return rows


def check_memory():
    rows = []
    info = meminfo()
    if not info or "MemTotal" not in info:
        rows.append(finding("system", "memory-unknown", "warning"))
    else:
        total, free = info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))
        values = {"total_gb": round(total / GIB, 1), "free_gb": round(free / GIB, 1)}
        if free < MEMORY_FREE_PROBLEM:
            rows.append(finding("system", "memory-low", "problem", open_fix("services"), **values))
        elif total < MEMORY_TOTAL_WARNING:
            rows.append(finding("system", "memory-small", "warning", None, **values))
        else:
            rows.append(finding("system", "memory-ok", "ok", **values))
    gpus = gpu_memory()
    if not gpus:
        rows.append(finding("system", "vram-none", "info"))
    else:
        for gpu in gpus:
            values = {"gpu": gpu["name"], "total_gb": round(gpu["total"] / 1024, 1),
                      "used_gb": round(gpu["used"] / 1024, 1)}
            if gpu["total"] and gpu["used"] / gpu["total"] >= VRAM_FULL:
                rows.append(finding("system", "vram-full", "warning", open_fix("models"), **values))
            else:
                rows.append(finding("system", "vram-ok", "ok", **values))
    return rows


def check_tools():
    missing = [tool for tool in TOOLS if not which(tool)]
    if missing:
        return [finding("tools", "tools-missing", "problem", open_fix("setup"), missing=", ".join(missing))]
    return [finding("tools", "tools-ok", "ok", tools=", ".join(TOOLS))]


def check_accounts():
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(cli_status, ("claude", "codex", "github")))
    result = []
    for row in rows:
        name = {"claude": "Claude", "codex": "Codex", "github": "GitHub CLI"}[row["id"]]
        state = row.get("state")
        if state == "signed-in":
            result.append(finding("accounts", "signed-in", "ok", name=name))
        elif state == "missing":
            result.append(finding("accounts", "cli-missing", "warning", open_fix("setup"), name=name))
        elif state == "signed-out":
            result.append(finding("accounts", "signed-out", "warning", open_fix("accounts"), name=name))
        else:
            result.append(finding("accounts", "sign-in-unknown", "warning", open_fix("accounts"), name=name))
    return result


def check_ollama():
    result = ollama_status()
    if result.get("state") == "down":
        if not result.get("cli"):
            return [finding("ollama", "ollama-missing", "warning", open_fix("setup"))]
        fix = {"id": "start-ollama", "kind": "auto", "command": "az-agents stack only-ollama"}
        return [finding("ollama", "ollama-down", "problem", fix)]
    if result.get("state") != "ready":
        return [finding("ollama", "ollama-unhealthy", "warning", open_fix("services"))]
    models = result.get("models") or []
    if not models:
        return [finding("ollama", "ollama-no-models", "warning", open_fix("models"))]
    return [finding("ollama", "ollama-ok", "ok", count=len(models))]


def check_services():
    services = [item for item in stack_status.SERVICES if item[0] != "ollama"]
    with ThreadPoolExecutor(max_workers=len(services)) as pool:
        states = list(pool.map(lambda item: service_state(item[2], stack_status.SERVICE_HEALTH[item[0]]), services))
    rows = []
    up = []
    for (key, name, port), state in zip(services, states):
        if state == "waiting":
            rows.append(finding("services", "service-unhealthy", "warning", open_fix("services"), name=name, port=port))
        elif state == "ready":
            up.append(name)
    rows.insert(0, finding("services", "services-summary", "info" if not up else "ok",
                           None, running=", ".join(up) or "—", count=len(up), total=len(services)))
    return rows


def runner_label(home):
    return Path(home).name


def check_runners():
    homes = runner_homes()
    if not homes:
        return [finding("runner", "runner-none", "info")]
    loops = processes()
    rows = []
    for home in homes:
        home = Path(home)
        label = runner_label(home)
        data = runner_snapshot(home)
        if "error" in data:
            rows.append(finding("runner", "runner-error", "problem", open_fix("runner"), runner=label))
            continue
        queue = data.get("queue") or {}
        pending, failed = len(queue.get("pending") or []), queue.get("failed") or []
        current = data.get("current") or {}
        if data.get("active"):
            rows.append(finding("runner", "runner-running", "ok", runner=label, pending=pending))
            started = current.get("started_at")
            if (current.get("status") == "running" and isinstance(started, (int, float))
                    and time.time() - started > LONG_TASK):
                rows.append(finding("runner", "runner-long-task", "warning", open_fix("runner"), runner=label,
                                    task=str(current.get("task", "?")), hours=round((time.time() - started) / 3600, 1)))
        else:
            fix = {"id": f"start-runner:{label}", "kind": "confirm",
                   "command": f"RUNNER_HOME={home} az-agents runner-window start"}
            if data.get("paused"):
                rows.append(finding("runner", "runner-stopped-paused", "info", fix, runner=label, pending=pending))
            else:
                rows.append(finding("runner", "runner-stopped", "problem" if pending else "info", fix,
                                    runner=label, pending=pending))
            last = current.get("last") if isinstance(current.get("last"), dict) else {}
            if last.get("status") == "running":
                rows.append(finding("runner", "runner-interrupted", "warning", open_fix("runner"),
                                    runner=label, task=str(last.get("task", "?"))))
        mine = sorted((item for item in loops if item["home"] == str(home.resolve())), key=lambda item: item["started"])
        if len(mine) > 1:
            holders = lock_holders(home / "state/lock")
            keep = next((item for item in mine if item["pid"] in holders), mine[0])
            for extra in mine:
                if extra is not keep:
                    fix = {"id": f"stop-runner:{extra['pid']}", "kind": "confirm", "command": f"kill -TERM {extra['pid']}"}
                    rows.append(finding("runner", "runner-duplicate", "problem", fix, runner=label,
                                        pid=extra["pid"], keep=keep["pid"]))
        if failed:
            rows.append(finding("runner", "runner-failed", "warning", open_fix("runner"), runner=label,
                                count=len(failed), tasks=", ".join(failed[:5])))
        holds = sorted(path.stem for path in (home / "state").glob("*.hold"))
        if holds:
            rows.append(finding("runner", "runner-holds", "info", open_fix("runner"), runner=label,
                                count=len(holds), tasks=", ".join(holds[:5])))
        size = sum(path.stat().st_size for path in (home / "logs").glob("*") if path.is_file())
        if size > LOG_WARNING:
            rows.append(finding("runner", "runner-logs-large", "warning", None, runner=label,
                                size_gb=round(size / GIB, 1), path=str(home / "logs")))
    return rows


def task_header(text):
    header, _, prompt = text.partition("\n\n")
    config = dict(line.split("=", 1) for line in header.splitlines() if "=" in line)
    return config, prompt.strip()


def check_queue():
    rows = []
    try:
        agents = set(executors.load()) | {"auto", "script"}
    except (OSError, ValueError):
        agents = None
    for home in map(Path, runner_homes()):
        label = runner_label(home)
        known = {path.stem for folder in ("pending", "done", "failed") for path in (home / folder).glob("*.md")}
        broken, unknown, invalid, graph = [], [], [], {}
        for path in sorted((home / "pending").glob("*.md")):
            try:
                config, prompt = task_header(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                broken.append(path.name)
                continue
            agent = config.get("AGENT", "auto")
            if (not config.get("REPO") or not prompt or not (config.get("OUTPUT") or config.get("VERIFY"))
                    or (agents is not None and agent not in agents)):
                broken.append(path.name)
            requires = config.get("REQUIRES", "").split()
            if any(Path(item).name != item or item.startswith(".") for item in requires):
                invalid.append(path.stem)
                continue
            missing = [item for item in requires if item not in known]
            if missing:
                unknown.append(f"{path.stem} → {', '.join(missing)}")
            graph[path.stem] = [item for item in requires if (home / "pending" / f"{item}.md").is_file()]
        cycle = sorted(find_cycle(graph))
        if broken:
            rows.append(finding("queue", "queue-broken", "problem", open_fix("runner"), runner=label,
                                count=len(broken), tasks=", ".join(broken[:5])))
        if invalid:
            rows.append(finding("queue", "queue-requires-invalid", "problem", open_fix("runner"), runner=label,
                                tasks=", ".join(invalid[:5])))
        if unknown:
            rows.append(finding("queue", "queue-requires-unknown", "problem", open_fix("runner"), runner=label,
                                tasks="; ".join(unknown[:5])))
        if cycle:
            rows.append(finding("queue", "queue-requires-cycle", "problem", open_fix("runner"), runner=label,
                                tasks=", ".join(cycle[:5])))
        if not (broken or invalid or unknown or cycle):
            rows.append(finding("queue", "queue-ok", "ok", runner=label,
                                count=len(list((home / "pending").glob("*.md")))))
    return rows or [finding("queue", "runner-none", "info")]


def find_cycle(graph):
    """Tasks that take part in a REQUIRES cycle among pending tasks."""
    members, state = set(), {}

    def visit(node, path):
        state[node] = 1
        path.append(node)
        for nxt in graph.get(node, ()):
            if state.get(nxt) == 1:
                members.update(path[path.index(nxt):])
            elif state.get(nxt) is None:
                visit(nxt, path)
        path.pop()
        state[node] = 2

    for node in graph:
        if state.get(node) is None:
            visit(node, [])
    return members


def settings_paths():
    folder = config_dir()
    return folder, [folder / name for name in SETTINGS_FILES]


def wrong_mode(path, wanted):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        return "type"
    if info.st_uid != os.getuid():
        return "owner"
    return "mode" if stat.S_IMODE(info.st_mode) != wanted else None


def check_settings():
    folder, files = settings_paths()
    rows = []
    if not folder.is_dir():
        return [finding("settings", "settings-missing", "info", open_fix("setup"))]
    loose, foreign, commands = [], [], []
    for path, wanted in [(folder, 0o700), *((path, 0o600) for path in files)]:
        if not path.exists() and not path.is_symlink():
            continue
        problem = wrong_mode(path, wanted)
        if problem == "mode":
            loose.append(path.name if path != folder else f"{path.name}/")
            commands.append(f"chmod {wanted:o} {shlex.quote(str(path))}")
        elif problem:
            foreign.append(path.name)
    if loose:
        fix = {"id": "chmod-settings", "kind": "auto", "command": " && ".join(commands)}
        rows.append(finding("settings", "settings-permissions", "problem", fix, files=", ".join(loose)))
    if foreign:
        rows.append(finding("settings", "settings-foreign", "problem", None, files=", ".join(foreign)))
    for name in JSON_FILES:
        path = folder / name
        if path.is_file() and not path.is_symlink():
            try:
                if not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
                    raise ValueError
            except (OSError, ValueError):
                rows.append(finding("settings", "settings-invalid", "problem",
                                    open_fix("agents" if name == "agents.json" else "settings"), file=name))
    if not rows:
        rows.append(finding("settings", "settings-ok", "ok"))
    return rows


def installer():
    runtime = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "az-ai-center/web/current"
    return runtime / "launcher/web/install.sh"


def check_shortcuts():
    script = installer()
    fix = {"id": "reinstall-shortcuts", "kind": "confirm", "command": f"bash {shlex.quote(str(script))}", "terminal": True}
    if not wsl_host():
        desktop = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "applications/az-ai-center-new.desktop"
        if desktop.is_file():
            return [finding("shortcuts", "shortcut-ok", "ok", place="Linux")]
        return [finding("shortcuts", "shortcut-missing", "warning",
                        fix if script.is_file() else None, items=desktop.name)]
    folders = windows_dirs()
    if folders is None:
        return [finding("shortcuts", "windows-interop", "warning", None, command="wsl --shutdown")]
    app = folders["local"] / "AZ AI Center New"
    menu = folders["roaming"] / "Microsoft/Windows/Start Menu/Programs" / f"{SHORTCUT_NAME}.lnk"
    missing = [label for label, path in (("app.py", app / "app.py"), ("venv", app / "venv"),
                                         ("Start menu", menu)) if not path.exists()]
    rows = []
    if missing:
        rows.append(finding("shortcuts", "shortcut-missing", "warning",
                            fix if script.is_file() else None, items=", ".join(missing)))
    else:
        rows.append(finding("shortcuts", "shortcut-ok", "ok", place="Windows"))
    classic = folders["local"] / "AZ AI Center/AZ AI Center.exe"
    rows.append(finding("shortcuts", "classic-ok" if classic.is_file() else "classic-missing", "info"))
    return rows


def check_version():
    try:
        info = installation()
    except Exception:  # an unreadable installation is reported, never raised
        info = {"status": "error"}
    if info.get("status") != "ready":
        try:
            import updates
            version = updates.runtime_version(center_root())
        except Exception:
            version = "?"
        return [finding("version", "version-unmanaged", "info", open_fix("updates"), version=version)]
    versions = info.get("versions") or []
    return [finding("version", "version-ok", "ok", open_fix("updates"), version=info.get("installed", "?"),
                    count=len(versions))]


def check_kit():
    try:
        data, kit = kit_config()
    except (OSError, ValueError):
        return [finding("kit", "kit-invalid", "problem", open_fix("skills"))]
    if not data.get("sources"):
        return [finding("kit", "kit-empty", "info", open_fix("skills"))]
    rows = []
    for source in data["sources"]:
        name = source.get("name", "?")
        if not source.get("enabled", True):
            continue
        try:
            root = Path(source["path"]) if kit.git_backed(source) else kit.root(source)
        except (KeyError, TypeError):
            root = None
        if root is None or not root.exists():
            rows.append(finding("kit", "kit-source-missing", "problem", open_fix("skills"), name=name))
        elif not source.get("license"):
            rows.append(finding("kit", "kit-license", "warning", open_fix("skills"), name=name))
        elif kit.git_backed(source) and not kit.pinned(source):
            rows.append(finding("kit", "kit-unpinned", "warning", open_fix("skills"), name=name))
    if not rows:
        rows.append(finding("kit", "kit-ok", "ok", count=len(data["sources"]),
                            enabled="on" if data.get("enabled") else "off"))
    return rows


CHECKS = {
    "system": (check_wsl, check_disks, check_memory),
    "tools": (check_tools,),
    "accounts": (check_accounts,),
    "ollama": (check_ollama,),
    "services": (check_services,),
    "runner": (check_runners,),
    "queue": (check_queue,),
    "settings": (check_settings,),
    "shortcuts": (check_shortcuts,),
    "version": (check_version,),
    "kit": (check_kit,),
}
FIX_CHECK = {"chmod-settings": "settings", "start-ollama": "ollama", "start-runner": "runner",
             "stop-runner": "runner", "reinstall-shortcuts": "shortcuts"}
ORDER = {"problem": 0, "warning": 1, "info": 2, "ok": 3}


def safe(check):
    try:
        return check()
    except Exception as error:  # one broken check must not hide the others
        return [finding(check.__name__.removeprefix("check_"), "check-error", "warning", None,
                        error=type(error).__name__)]


def run_checks(groups=None):
    names = groups or list(CHECKS)
    functions = [function for name in names for function in CHECKS[name]]
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        results = list(pool.map(safe, functions))
    rows = [row for result in results for row in result]
    counts = {state: sum(row["state"] == state for row in rows) for state in ORDER}
    return {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "groups": names,
            "findings": rows, "counts": counts}


# ---- fixes -----------------------------------------------------------------

def fix_chmod():
    folder, files = settings_paths()
    changed = []
    for path, wanted in [(folder, 0o700), *((path, 0o600) for path in files)]:
        if not path.exists() or wrong_mode(path, wanted) != "mode":
            continue
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if wanted == 0o700 else 0))
        try:
            os.fchmod(fd, wanted)
        finally:
            os.close(fd)
        changed.append(path.name)
    return {"changed": changed}


def fix_start_ollama():
    code, _ = run(["bash", agents_cli(), "stack", "only-ollama"], timeout=90)
    if code != 0:
        raise DoctorError("command")
    for _ in range(20):
        if ollama_status().get("state") == "ready":
            return {}
        time.sleep(0.5)
    raise DoctorError("not-ready")


def fix_start_runner(home):
    code, out = run([sys.executable, str(HERE / "runner_window.py"), "start"], timeout=30,
                    env=os.environ | {"RUNNER_HOME": str(home)})
    if code != 0:
        raise DoctorError("command")
    return {}


def fix_stop_runner(pid):
    os.kill(pid, signal.SIGTERM)
    for _ in range(40):
        if not Path(f"/proc/{pid}").exists():
            return {}
        time.sleep(0.25)
    raise DoctorError("still-running")


def apply_fix(fix_id, confirmed=False, in_terminal=False):
    match = FIX_ID.fullmatch(fix_id or "")
    if not match:
        raise DoctorError("unknown-fix")
    current = run_checks([FIX_CHECK[match[1]]])["findings"]
    row = next((row for row in current if row["fix"] and row["fix"]["id"] == fix_id), None)
    if row is None:
        return {"status": "already-ok", "fix": fix_id}
    fix = row["fix"]
    if fix["kind"] == "confirm" and not confirmed:
        raise DoctorError("confirm")
    if fix.get("terminal"):
        if not in_terminal:
            return {"status": "terminal", "fix": fix_id}
        # Runs in the visible terminal the launcher opened, with the user watching.
        if subprocess.call(["bash", str(installer())]) != 0:
            raise DoctorError("command")
        return {"status": "fixed", "fix": fix_id}
    if match[1] == "chmod-settings":
        result = fix_chmod()
    elif match[1] == "start-ollama":
        result = fix_start_ollama()
    elif match[1] == "start-runner":
        home = next(Path(home) for home in runner_homes() if runner_label(home) == match[2])
        result = fix_start_runner(home)
    else:
        result = fix_stop_runner(row["vars"]["pid"])
    return {"status": "fixed", "fix": fix_id, **result}


# ---- support report ---------------------------------------------------------

SECRET_NAME = r"[A-Za-z0-9_.-]*(?:key|token|secret|passw(?:or)?d|passwd|auth|credential|cookie|session|bearer)[A-Za-z0-9_.-]*"
PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[private key]"),
    (re.compile(r"\b(?:sk|rk|pk)-(?:ant-|proj-)?[A-Za-z0-9_-]{12,}"), "[key]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), "[token]"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), "[token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[key]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}"), "[token]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "[key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[token]"),
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [token]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1[credentials]@"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email]"),
    (re.compile(rf"(?i)([?&]{SECRET_NAME}=)[^&\s\"']+"), r"\1[masked]"),
    (re.compile(rf"(?i)(\"{SECRET_NAME}\"\s*:\s*)\"[^\"]*\""), r'\1"[masked]"'),
    (re.compile(rf"(?im)^(\s*(?:export\s+)?{SECRET_NAME}\s*[=:]\s*).+$"), r"\1[masked]"),
    (re.compile(r"\b[A-Fa-f0-9]{40,}\b|\b[A-Za-z0-9_-]{40,}\b"), "[long value]"),
)


def known_secrets():
    """Literal secret values present on this machine, masked wherever they appear."""
    values = set()
    try:
        values.update(value for value, _ in accounts.read_keys(accounts.secrets_path()).values())
    except (OSError, ValueError):
        pass
    for path in (config_dir() / "ui-token",):
        try:
            values.add(path.read_text(encoding="utf-8").strip())
        except OSError:
            pass
    name = re.compile(SECRET_NAME, re.I)
    values.update(value for key, value in os.environ.items() if name.fullmatch(key))
    return sorted((value for value in values if len(value) >= 6), key=len, reverse=True)


def redact(text, secrets=()):
    for value in secrets:
        text = text.replace(value, "[secret]")
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def tail(path, lines=REPORT_LOG_LINES, limit=256 * 1024):
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - limit))
            data = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])


def report_files(result):
    files = {"doctor.json": json.dumps(result, ensure_ascii=False, indent=2)}
    versions = []
    for argv in (("git", "--version"), ("gh", "--version"), ("python3", "--version"), ("tmux", "-V"),
                 ("ollama", "--version"), ("claude", "--version"), ("codex", "--version")):
        if which(argv[0]):
            code, out = run(list(argv), timeout=10)
            versions.append(f"{' '.join(argv)}: {(out.strip().splitlines() or ['?'])[0] if code == 0 else 'error'}")
        else:
            versions.append(f"{argv[0]}: not installed")
    release = ""
    try:
        release = Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        pass
    files["system.txt"] = "\n".join([f"platform: {platform.platform()}", f"python: {sys.version.split()[0]}",
                                     f"wsl: {os.getenv('WSL_DISTRO_NAME', '')}", "", release, "", *versions])
    folder, paths = settings_paths()
    lines = []
    for path in [folder, *paths]:
        try:
            info = path.lstat()
            lines.append(f"{path.name}: mode {stat.S_IMODE(info.st_mode):o}, {info.st_size} bytes")
        except OSError:
            lines.append(f"{path.name}: missing")
    files["settings/files.txt"] = "\n".join(lines)
    for name in JSON_FILES:  # secrets.env and config are never copied, only described above
        path = folder / name
        if path.is_file() and not path.is_symlink():
            files[f"settings/{name}"] = path.read_text(encoding="utf-8", errors="replace")[:256 * 1024]
    try:
        files["status.json"] = json.dumps(stack_status.collect(), ensure_ascii=False, indent=2)
    except Exception as error:
        files["status.json"] = json.dumps({"error": type(error).__name__})
    for home in map(Path, runner_homes()):
        label = runner_label(home)
        listing = {folder: sorted(path.name for path in (home / folder).glob("*.md"))
                   for folder in ("pending", "done", "failed")}
        files[f"runner/{label}/queue.json"] = json.dumps(listing, indent=2)
        for name in ("current.json", "queue-state.json"):
            path = home / "state" / name
            if path.is_file():
                files[f"runner/{label}/{name}"] = tail(path, 2000)
        logs = sorted((path for path in (home / "logs").glob("*.log") if path.is_file()),
                      key=lambda path: path.stat().st_mtime)[-3:]
        for path in logs:
            files[f"runner/{label}/logs/{path.name}"] = tail(path)
    server_log = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "az-agents/ui-server.log"
    if server_log.is_file():
        files["launcher/ui-server.log"] = tail(server_log)
    return files


def build_report(output=None):
    result = run_checks()
    secrets = known_secrets()
    files = report_files(result)
    folder = Path(output) if output else Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "az-agents/doctor-reports"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"az-doctor-{stamp}.zip"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", "AZ AI Center Doctor report. Keys, tokens, passwords and email addresses "
                                       "are masked. secrets.env is never included.\n")
        for name, text in files.items():
            archive.writestr(name, redact(text, secrets))
    temp = target.with_suffix(".zip.part")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(buffer.getvalue())
    temp.replace(target)
    return {"path": str(target), "folder": str(folder), "files": len(files) + 1, "bytes": target.stat().st_size}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check").add_argument("--group", action="append", choices=sorted(CHECKS))
    fix = commands.add_parser("fix")
    fix.add_argument("fix")
    fix.add_argument("--confirmed", action="store_true")
    fix.add_argument("--in-terminal", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("report").add_argument("--output")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        if args.action == "check":
            result = run_checks(args.group)
        elif args.action == "fix":
            result = apply_fix(args.fix, args.confirmed, args.in_terminal)
        else:
            result = build_report(args.output)
    except (DoctorError, OSError, StopIteration, subprocess.SubprocessError) as error:
        code = str(error) if isinstance(error, DoctorError) else "filesystem" if isinstance(error, OSError) else "command"
        print(json.dumps({"error": code}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
