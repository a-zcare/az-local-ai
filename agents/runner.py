#!/usr/bin/env python3
"""Persistent WSL queue for AZ AI Center."""
import argparse
from collections import deque
from datetime import datetime, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import time
from urllib.request import ProxyHandler, build_opener
from zoneinfo import ZoneInfo

HOME = Path.home()
ROOT = Path(os.getenv("RUNNER_HOME", HOME / "az-runner")).resolve()
STATE = ROOT / "state"
LOGS = ROOT / "logs"
AGENTS = ("claude", "codex", "qwen")
COOLDOWN = int(os.getenv("COOLDOWN_SEC", "1800"))
POLL = int(os.getenv("POLL_SEC", "30"))
MAX_FAILURES = int(os.getenv("MAX_ATTEMPTS", "3"))
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
LIMIT = re.compile(
    r"^(?:error:\s*)?(?:you(?:['’]ve| have) hit your\b.*\blimit\b"
    r"|(?:claude ai )?usage limit (?:has been )?reached\b|rate limit reached\b"
    r"|(?:insufficient quota|quota exceeded|too many requests)\b"
    r"|(?:error:\s*)?your workspace is out of credits\b)"
    r"|\b(?:http(?: error)?|status(?: code)?|unexpected status)\s*[:=]?\s*429\b"
    r"|^(?:api )?error:\s*429\b|[\"'](?:rate_limit_error|usage_limit_reached|insufficient_quota)[\"']", re.I
)
RESET = re.compile(
    r"(?:resets?\s+(?:at\s+)?|try again at\s+)(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s*\(([^)]+)\))?", re.I
)
AUTH = re.compile(r"not logged in|please (?:log|sign) in|authentication failed|unauthorized|invalid (?:api key|token)|\b(?:status|http|api error)\s*[:=]?\s*401\b", re.I)
NETWORK = re.compile(r"connection (?:refused|reset|timed out)|fetch failed|network (?:error|unreachable)|failed to connect|temporary failure in name resolution|\b(?:econnreset|etimedout|econnrefused)\b", re.I)


def atomic(path, value):
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    temp.write_text(str(value), encoding="utf-8")
    temp.replace(path)


def read(path, default=""):
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return default


def number(path):
    value = read(path)
    return int(value) if value.isdecimal() else 0


def reported_reset(line, now):
    match = RESET.search(line)
    if not match:
        return None
    try:
        hour, minute, period, zone = match.groups()
        local = datetime.fromtimestamp(now, ZoneInfo(zone) if zone else None)
        hour = int(hour)
        if period:
            hour = hour % 12 + (12 if period.lower() == "pm" else 0)
        reset = local.replace(hour=hour, minute=int(minute or 0), second=0, microsecond=0)
        if reset.timestamp() <= now:
            reset += timedelta(days=1)
        return int(reset.timestamp())
    except (ValueError, KeyError):
        return None


def classify(lines, rc, now, include_reset=False):
    clean = [ANSI.sub("", line).strip().removeprefix("^@").lstrip("\x00")
             for line in lines]
    for line in reversed(clean):
        if LIMIT.search(line):
            reset = reported_reset(line, now)
            decision = ("quota", reset + 10 if reset else now + COOLDOWN)
            return (*decision, reset) if include_reset else decision
    if rc:
        for kind, pattern, delay in (("auth", AUTH, 900), ("network", NETWORK, 60)):
            if any(pattern.search(line) for line in clean):
                return (kind, now + delay, None) if include_reset else (kind, now + delay)
        decision = ("execution", now + min(POLL, 60))
        return (*decision, None) if include_reset else decision
    return ("ok", 0, None) if include_reset else ("ok", 0)


def local_config(name, default):
    config = Path(os.getenv("XDG_CONFIG_HOME", HOME / ".config")) / "az-agents/config"
    match = re.search(rf"^{name}=([^\s#]+)", read(config), re.M)
    return os.getenv(name, match.group(1) if match else default)


def agent_enabled(agent):
    if agent == "qwen":
        return local_config("LOCAL_AI", "off") == "on"
    return local_config(f"{agent.upper()}_ENABLED", "on") == "on"


def agent_order(value):
    order = [part.strip() for part in value.split(",")]
    if not order or len(set(order)) != len(order) or any(agent not in AGENTS for agent in order):
        raise ValueError("ORDER must list distinct agents: claude,codex,qwen")
    return order


def heartbeat(status, **data):
    update(status=status, pid=os.getpid(), **data)


def model():
    return local_config("QWEN_MODEL", "qwen3.5:9b")


def qwen_ready():
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open("http://127.0.0.1:11434/api/tags", timeout=2) as response:
            return any(item["name"] == model() for item in json.load(response)["models"])
    except (OSError, ValueError, KeyError):
        return False


def command(agent, full, config=None):
    config = config or {}
    override = os.getenv(f"{agent.upper()}_CMD")
    if override:
        return shlex.split(override)
    if agent == "claude":
        # Per-task MAX_TURNS / CLAUDE_MODEL headers override local defaults. A higher turn
        # budget avoids restarts that re-read the whole task context and waste quota.
        turns = config.get("MAX_TURNS") or local_config("CLAUDE_MAX_TURNS", "120")
        if not str(turns).isdigit() or not 1 <= int(turns) <= 500:
            raise ValueError("MAX_TURNS must be an integer between 1 and 500")
        model_name = config.get("CLAUDE_MODEL") or local_config("CLAUDE_MODEL", "")
        argv = ["claude", "-p", "--max-turns", str(turns)]
        if model_name:
            argv += ["--model", model_name]
        return argv + (
            ["--dangerously-skip-permissions"] if full else ["--permission-mode", "acceptEdits"]
        )
    flags = ["--dangerously-bypass-approvals-and-sandbox"] if full else ["--sandbox", "workspace-write"]
    if agent == "codex":
        model_name = config.get("CODEX_MODEL") or local_config("CODEX_MODEL", "")
        return ["codex", "exec"] + (["-m", model_name] if model_name else []) + flags
    profile = os.path.expanduser(os.path.expandvars(local_config("QWEN_CODEX_HOME", "$HOME/.codex-qwen")))
    return ["env", f"CODEX_HOME={profile}", "codex", "exec", "--oss",
            "--local-provider", "ollama", "-m", model(), "--sandbox", "workspace-write"]


def run(argv, repo, logfile, *lock_fds):
    tail = deque(maxlen=80)
    env = os.environ.copy()
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY",
                 "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "DEEPSEEK_API_KEY", "CLAUDECODE"):
        env.pop(name, None)
    try:
        with logfile.open("x", encoding="utf-8", buffering=1) as stream:
            with subprocess.Popen(argv, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace", start_new_session=True,
                                  pass_fds=lock_fds) as proc:
                try:
                    for line in proc.stdout:
                        stream.write(line)
                        print(line, end="", flush=True)
                        tail.append(line)
                except BaseException:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                    raise
                return proc.wait(), tail
    except FileNotFoundError:
        return 127, ["CLI unavailable"]


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def update(**data):
    atomic(STATE / "current.json", json.dumps(data, ensure_ascii=False))


def log(message):
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    with (LOGS / "runner.log").open("a", encoding="utf-8") as stream:
        print(line, file=stream)


def task_attempt(path, full, lock_fd):
    header = read(path).partition("\n\n")[0]
    project = next((line.removeprefix("REPO=") for line in header.splitlines() if line.startswith("REPO=")), "")
    project = Path(project).expanduser().resolve()
    key = hashlib.sha256(os.fsencode(project)).hexdigest()
    with (STATE / f"project-{key}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "waiting"
        return attempt_locked(path, full, lock_fd, lock.fileno())


def prepare_context(name, repo, config, prompt):
    from local_context import digest, prepare

    directory = STATE / "context" / digest(str(repo))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / (digest(name) + ".report")
    logs = []
    for entry in LOGS.glob("*.log"):
        prefix, agent, attempt = (".." + entry.stem).rsplit(".", 2)
        if prefix == ".." + name and agent in AGENTS and attempt.isdecimal():
            logs.append(entry)
    prior = max(logs, key=lambda entry: entry.stat().st_mtime, default=None)
    result = prepare(STATE, repo, config, prompt, model(), prior)
    atomic(path, json.dumps(result | {"task": name}, ensure_ascii=False, indent=2))
    return result.get("category"), str(path)


def last_attempt(name, counter):
    # Logs survive resets and restoration of older queue state.
    latest = number(counter)
    for path in LOGS.iterdir():
        prefix, agent, attempt = (".." + path.stem).rsplit(".", 2)
        if prefix == ".." + name and agent in (*AGENTS, "script") and attempt.isdecimal():
            latest = max(latest, int(attempt))
        elif path.name.startswith(name + "."):
            suffix = path.name[len(name) + 1:]
            match = re.fullmatch(r"(\d+)\.(?:recover\.)?verify\.log", suffix)
            if match:
                latest = max(latest, int(match[1]))
    return latest


def attempt_locked(path, full, lock_fd, project_fd):
    name = path.stem
    receipt = STATE / f"{name}.verified"
    task_text = read(path)
    if read(receipt) == hashlib.sha256(task_text.encode()).hexdigest():
        return "done"
    header, _, prompt = task_text.partition("\n\n")
    config = dict(line.split("=", 1) for line in header.splitlines() if "=" in line)
    repo = Path(config.get("REPO", "")).expanduser().resolve()
    target = config.get("AGENT", "auto")
    output = config.get("OUTPUT")
    verify = config.get("VERIFY", os.getenv("VERIFY_CMD", ""))
    deterministic = target == "script"
    if not config.get("REPO") or not prompt or target not in (*AGENTS, "auto", "script"):
        raise ValueError("invalid REPO, AGENT or prompt")
    if git(repo, "rev-parse", "--is-inside-work-tree") != "true":
        raise ValueError("REPO must be a Git worktree")
    if not (output or verify):
        raise ValueError("set OUTPUT or VERIFY to define completion")
    if output:
        output = repo / Path(output).expanduser()

    if (STATE / f"{name}.hold").exists():
        return "waiting"
    dependencies = config.get("REQUIRES", "").split()
    if any(Path(item).name != item for item in dependencies):
        raise ValueError("REQUIRES must list queue task names")
    if any(not (ROOT / "done" / f"{item}.md").is_file() for item in dependencies):
        return "waiting"
    category = config.get("CATEGORY")
    context_path = None
    if agent_enabled("qwen") and (config.get("LOCAL_CONTEXT") == "yes" or
                                  config.get("PUBLIC_TOPIC") or config.get("DOCS")):
        heartbeat("preparing context", task=name, project=str(repo))
        try:
            suggested, context_path = prepare_context(name, repo, config, prompt)
        except (OSError, ValueError) as error:
            log(f"{name}: local context unavailable ({type(error).__name__})")
        else:
            category = category or suggested
    override_order = config.get("ORDER") or local_config("AGENT_ORDER", "")
    order = [target] if target != "auto" else agent_order(override_order or ",".join(AGENTS))
    allowed_qwen = target == "qwen" or (
        config.get("LOCAL_OK") == "yes" and config.get("CRITICAL") != "yes")
    if target == "auto" and not override_order:
        preferred = {"architecture": "claude", "development": "codex",
                     "testing": "codex", "routine": "qwen"}.get(category)
        if preferred in order:
            order.remove(preferred)
            order.insert(0, preferred)
    allowed = ["script"] if deterministic else [
        a for a in order if agent_enabled(a) and (a != "qwen" or allowed_qwen)]
    if deterministic:
        script = (repo / config.get("SCRIPT", "")).resolve()
        if not script.is_relative_to(repo) or not script.is_file() or not os.access(script, os.X_OK):
            raise ValueError("SCRIPT must name a reviewed executable within REPO")
    if target == "auto" and local_config("AUTO_SWITCH", "on") == "off":
        allowed = allowed[:1]
    now = int(time.time())
    failures = STATE / f"{name}.failures"
    eligible = []
    for candidate in allowed:
        if number(STATE / f"{candidate}.blocked") > now:
            continue
        if number(STATE / f"{name}.{candidate}.retry") > now:
            continue
        argv = [str(script)] if deterministic else command(candidate, full, config)
        if candidate == "qwen" and not os.getenv("QWEN_CMD"):
            if not shutil.which("codex"):
                continue
            if not qwen_ready():
                from local_context import ensure
                try:
                    ensure("model")
                except (OSError, ValueError, subprocess.SubprocessError):
                    atomic(STATE / f"{name}.qwen.retry", now + 120)
                    continue
                if not qwen_ready():
                    continue
        elif not shutil.which(argv[0]):
            continue
        eligible.append(candidate)
        break

    attempts = STATE / f"{name}.attempts"
    previous = last_attempt(name, attempts)
    if not eligible and not (previous and verify):
        return "waiting"
    branch = config.get("BRANCH")
    if branch and git(repo, "branch", "--show-current") != branch:
        git(repo, "check-ref-format", "--branch", branch)
        if git(repo, "status", "--porcelain"):
            raise ValueError("requested branch differs from current dirty worktree")
        if git(repo, "branch", "--list", branch):
            git(repo, "switch", "--", branch)
        else:
            git(repo, "switch", "-c", branch)
    az = repo / ".az"
    az.mkdir(exist_ok=True)
    exclude = repo / git(repo, "rev-parse", "--git-path", "info/exclude")
    if ".az/" not in read(exclude).splitlines():
        with exclude.open("a") as stream:
            stream.write("\n.az/\n")
    ledger = az / f"{name}.ledger.md"

    def record(message):
        snapshot = f"branch={git(repo, 'branch', '--show-current')} HEAD={git(repo, 'rev-parse', '--short', 'HEAD')}"
        log(f"{name}: {message} {snapshot}")
        with ledger.open("a", encoding="utf-8") as stream:
            print(f"{message} {snapshot}", file=stream)
        with (az / "HANDOFF.md").open("a", encoding="utf-8") as stream:
            print(f"- {name}: {message} {snapshot}", file=stream)
            print(git(repo, "status", "--short"), file=stream)

    def run_attempt(command, attempt_log):
        try:
            return run(command, repo, attempt_log, lock_fd, project_fd)
        except KeyboardInterrupt:
            record(f"STOP: interrupted; task kept pending; {attempt_log}")
            raise

    recovered_log = LOGS / f"{name}.{previous}.recover.verify.log"
    if previous and verify and (not output or (output.is_file() and output.stat().st_size)) and not recovered_log.exists():
        rc, _ = run_attempt(["bash", "-c", verify], recovered_log)
        if rc == 0:
            record(f"DONE: recovered verified output from attempt {previous}; {recovered_log}")
            atomic(receipt, hashlib.sha256(task_text.encode()).hexdigest())
            return "done"
    if number(failures) >= MAX_FAILURES:
        return "failed"
    if not eligible:
        return "waiting"
    agent = eligible[0]
    attempt = previous + 1
    from skill_kit import render
    skill_context = "" if deterministic else render(agent, repo, category or "", automatic=config.get("SKILLS") == "auto")
    atomic(attempts, attempt)
    logfile = LOGS / f"{name}.{agent}.{attempt}.log"
    heartbeat("running", task=name, project=str(repo), agent=agent, attempt=attempt,
              stage=config.get("STAGE", name), started_at=int(time.time()), log=str(logfile), context=context_path)
    log(f"{name}: {agent}, attempt {attempt}, {repo}")
    if context_path:
        log(f"{name}: local advisory context {context_path}")
    remote = "Do not push or alter remote state."
    never = "Never change visibility or permissions, rewrite history, deploy, or expose secrets."
    if full and agent in ("claude", "codex") and config.get("REMOTE") == "private":
        remote = (
            "You may perform only the operator-approved operations on explicitly named private "
            "repositories in this task, after verifying access, privacy, licenses and required checks."
        )
    elif full and agent in ("claude", "codex") and config.get("REMOTE") == "approved":
        # Owner-approved publication: only the operations the task names and DECISIONS.md records.
        remote = (
            "You may perform only the owner-approved remote operations that this task lists and that "
            "DECISIONS.md records as approved by the owner, including creating the named repositories "
            "and publishing the named GitHub Pages sites, after verifying privacy, licenses, required "
            "checks and a tested rollback."
        )
        never = ("Never change visibility or permissions of existing repositories, rewrite history, "
                 "force push, delete repositories or branches, or expose secrets.")
    result_requirement = f"Write the required task result to {output}. " if output else ""
    full_prompt = (
        f"Continue the existing task. Read STATE.md, .az/HANDOFF.md and {ledger} if present. "
        "Inspect git status and git diff; preserve existing work and do not repeat completed steps. "
        f"Record completed steps as DONE entries in {ledger} and update the handoff. "
        f"{remote} {never} "
        f"{result_requirement}Use defensive static review and existing functional tests only.\n\n" + prompt
    )
    if skill_context:
        full_prompt += "\n\nOptional project guidance:\n" + skill_context
    invocation = argv if deterministic else argv + [full_prompt]
    rc, tail = run_attempt(invocation, logfile)
    now = int(time.time())
    if deterministic:
        kind, retry, reset = ("execution", now + POLL, None) if rc else ("ok", 0, None)
    else:
        kind, retry, reset = classify(tail, rc, now, include_reset=True)
    if kind == "ok":
        if output and (not output.is_file() or not output.stat().st_size):
            kind = "verification"
        if kind == "ok" and verify:
            rc, _ = run_attempt(["bash", "-c", verify], LOGS / f"{name}.{attempt}.verify.log")
            if rc:
                kind = "verification"
    if kind == "ok" and not deterministic:
        atomic(STATE / f"{agent}.available", int(time.time()))
        (STATE / f"{agent}.reason").unlink(missing_ok=True)
        (STATE / f"{agent}.blocked").unlink(missing_ok=True)
    if kind == "ok":
        record(f"DONE: {agent}; completion checks passed; {logfile}")
        atomic(receipt, hashlib.sha256(task_text.encode()).hexdigest())
        return "done"
    if not deterministic and kind in ("quota", "auth", "network"):
        observe(agent, kind, retry, reset)
    else:
        atomic(failures, number(failures) + 1)
        atomic(STATE / f"{name}.{agent}.retry", retry or int(time.time()) + POLL)
    record(f"STOP: {agent}; {kind}; rc={rc}; {logfile}")
    return "retry"


def observe(agent, kind, retry, reset):
    atomic(STATE / f"{agent}.reason", kind)
    atomic(STATE / f"{agent}.blocked", retry)
    recovery = STATE / f"{agent}.recovery"
    if reset:
        atomic(recovery, reset)
    else:
        recovery.unlink(missing_ok=True)


def iso(timestamp):
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds") if timestamp else None


def paused():
    return any((STATE / flag).exists() for flag in ("paused", "session-paused"))


def snapshot():
    """Machine-readable runner state for AZ AI Center (no side effects beyond the status lock probe)."""
    raw = read(STATE / "current.json", "{}")
    try:
        current = json.loads(raw)
    except ValueError:
        current = {"status": "unknown"}
    running = False
    with (STATE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            running = True
    now = time.time()
    agents = []
    for agent in AGENTS:
        until = number(STATE / f"{agent}.blocked")
        if not agent_enabled(agent):
            state = "off"
        elif until > now:
            state = read(STATE / f"{agent}.reason") or "quota"
        elif current.get("status") == "running" and current.get("agent") == agent and running:
            state = "running"
        elif number(STATE / f"{agent}.available"):
            state = "ok"
        elif agent == "qwen":
            state = "ok" if qwen_ready() else "unavailable"
        else:
            state = "unknown"
        agents.append({
            "id": agent, "enabled": agent_enabled(agent), "state": state,
            "retry_at": iso(until) if until > now else None,
            "reset_at": iso(number(STATE / f"{agent}.recovery")) if until > now else None,
            "available_at": iso(number(STATE / f"{agent}.available")),
        })
    return {
        "home": str(ROOT), "active": running, "paused": paused(),
        "current": current if running else {"status": "stopped", "last": current},
        "queue": {folder: sorted(path.stem for path in (ROOT / folder).glob("*.md"))
                  for folder in ("pending", "done", "failed")},
        "agents": agents,
    }


def status():
    raw = read(STATE / "current.json", "{}")
    try:
        current = json.loads(raw)
    except ValueError:
        current = {"status": "unknown"}
    with (STATE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            current = {"status": "stopped", "last": current}
    print(json.dumps(current, ensure_ascii=False))
    for folder in ("pending", "done", "failed"):
        print(f"{folder}:")
        for path in sorted((ROOT / folder).glob("*.md")):
            print(f"  {path.name}")
    for agent in AGENTS:
        until = number(STATE / f"{agent}.blocked")
        reason = read(STATE / f"{agent}.reason")
        available = number(STATE / f"{agent}.available")
        recovery = number(STATE / f"{agent}.recovery")
        observed = f"available at {datetime.fromtimestamp(available).astimezone().isoformat(timespec='seconds')}" if available else "unknown"
        if not agent_enabled(agent):
            observed = "disabled"
        elif until > time.time():
            observed = f"{reason or 'quota'}; retry {datetime.fromtimestamp(until).astimezone().isoformat(timespec='seconds')}"
            if recovery:
                observed += f"; reported reset {datetime.fromtimestamp(recovery).astimezone().isoformat(timespec='seconds')}"
        print(f"{agent}: {observed}")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--status-json", action="store_true")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--task")
    parser.add_argument("--qwen-ready", action="store_true")
    parser.add_argument("--order", action="store_true")
    parser.add_argument("--observe", nargs=3, metavar=("AGENT", "LOG", "EXIT_CODE"))
    parser.add_argument("action", choices=("pause", "resume", "retry"), nargs="?")
    args = parser.parse_args()
    os.umask(0o077)
    for folder in ("pending", "done", "failed", "state", "logs"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
    if args.order:
        for agent in agent_order(local_config("AGENT_ORDER", ",".join(AGENTS))):
            if agent_enabled(agent):
                print(agent)
        return 0
    if args.qwen_ready:
        return 0 if qwen_ready() else 1
    if args.observe:
        agent, filename, rc = args.observe
        if agent not in AGENTS or not Path(filename).is_file():
            return 1
        with Path(filename).open("rb") as stream:
            stream.seek(max(0, Path(filename).stat().st_size - 65536))
            lines = stream.read().decode(errors="replace").splitlines()
        kind, retry, reset = classify(lines, int(rc), int(time.time()), include_reset=True)
        if kind not in ("quota", "auth", "network") or agent == "qwen":
            return 1
        observe(agent, kind, retry, reset)
        return 0
    if args.status:
        status()
        return 0
    if args.status_json:
        print(json.dumps(snapshot(), ensure_ascii=False))
        return 0
    if args.action in ("pause", "resume"):
        pause = STATE / "paused"
        if args.action == "pause":
            atomic(pause, "1")
        elif (STATE / "session-paused").exists():
            print("Queue is saved. Use az-agents resume-all.", file=sys.stderr)
            return 1
        else:
            pause.unlink(missing_ok=True)
        return 0
    with (STATE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Runner already active")
            return 1
        if args.action == "retry":
            if not args.task or Path(args.task).name != args.task:
                parser.error("retry requires --task NAME")
            src = ROOT / "failed" / (args.task + ".md")
            dst = ROOT / "pending" / src.name
            if not src.is_file() or dst.exists():
                parser.error("task must exist only in failed")
            for name in (f"{args.task}.failures", f"{args.task}.verified",
                         *(f"{args.task}.{a}.retry" for a in (*AGENTS, "script"))):
                (STATE / name).unlink(missing_ok=True)
            src.rename(dst)
            return 0
        try:
            while True:
                pending = sorted((ROOT / "pending").glob("*.md"))
                if args.task:
                    pending = [p for p in pending if p.stem == args.task]
                if paused() or not pending:
                    is_paused = paused()
                    heartbeat("paused" if is_paused else "idle")
                    if args.once or (args.task and not pending):
                        return 3 if is_paused else 0
                    time.sleep(POLL)
                    continue
                for path in pending:
                    try:
                        outcome = task_attempt(path, args.full, lock.fileno())
                    except FileExistsError as error:
                        # A log name collision is a runner fault, not a task failure:
                        # keep the task pending and the earlier log intact.
                        log(f"{path.name}: log collision, task kept pending ({error.filename})")
                        outcome = "waiting"
                    except (ValueError, subprocess.CalledProcessError, OSError) as error:
                        log(f"{path.name}: {error}")
                        outcome = "failed"
                    if outcome in ("done", "failed"):
                        destination = ROOT / outcome / path.name
                        if destination.exists():
                            log(f"{path.name}: destination already exists, pending preserved")
                            atomic(STATE / f"{path.stem}.hold", "destination already exists")
                            continue
                        path.rename(destination)
                        heartbeat(outcome, task=path.stem)
                        if args.task or args.once:
                            return 4 if outcome == "failed" else 0
                    if outcome == "retry":
                        break
                    if paused():
                        break
                else:
                    remaining = [path.stem for path in pending if path.is_file()]
                    if not remaining:
                        continue
                    holds = {name: reason for name in remaining
                             if (reason := read(STATE / f"{name}.hold"))}
                    heartbeat("waiting", tasks=remaining, holds=holds)
                    if args.once:
                        return 3
                    time.sleep(POLL)
        except KeyboardInterrupt:
            heartbeat("interrupted")
            return 130


if __name__ == "__main__":
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    raise SystemExit(main())
