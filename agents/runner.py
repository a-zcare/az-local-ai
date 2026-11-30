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
import sys
import threading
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
# TIMEOUT_MIN is in minutes; tests shrink the unit to seconds.
TIMEOUT_UNIT = int(os.getenv("TIMEOUT_UNIT_SEC", "60"))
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


def classify(lines, rc, now, include_reset=False, markers=(), cooldown=None):
    clean = [ANSI.sub("", line).strip().removeprefix("^@").lstrip("\x00")
             for line in lines]
    for line in reversed(clean):
        if LIMIT.search(line) or any(marker.casefold() in line.casefold() for marker in markers):
            reset = reported_reset(line, now)
            retry = (reset + 10 if reset else now + COOLDOWN) if cooldown is None else max(
                now + cooldown, reset + 10 if reset else 0)
            decision = ("quota", retry)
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


def agent_order(value, registry=AGENTS):
    order = [part.strip() for part in value.split(",")]
    if not order or len(set(order)) != len(order) or any(agent not in registry for agent in order):
        raise ValueError("ORDER must list distinct registry agents")
    return order


def heartbeat(status, **data):
    update(status=status, pid=os.getpid(), **data)


def model(config=None):
    return (config or {}).get("QWEN_MODEL") or local_config("QWEN_MODEL", "qwen3.5:9b")


def qwen_ready(config=None):
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open("http://127.0.0.1:11434/api/tags", timeout=2) as response:
            return any(item["name"] == model(config) for item in json.load(response)["models"])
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
            "--local-provider", "ollama", "-m", model(config), "--sandbox", "workspace-write"]


def run(argv, repo, logfile, *lock_fds, timeout=None, api_credential=None, entry=None):
    tail = deque(maxlen=80)
    from agent_registry import adapter_env
    env = adapter_env(entry or {}, api_credential)
    try:
        with logfile.open("x", encoding="utf-8", buffering=1) as stream:
            with subprocess.Popen(argv, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace", start_new_session=True,
                                  pass_fds=lock_fds) as proc:
                expired = threading.Event()

                def expire():
                    expired.set()
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                timer = threading.Timer(timeout, expire) if timeout else None
                if timer:
                    timer.daemon = True
                    timer.start()
                try:
                    for line in proc.stdout:
                        if api_credential:
                            line = line.replace(api_credential[1], "[REDACTED]")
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
                finally:
                    if timer:
                        timer.cancel()
                rc = proc.wait()
                if expired.is_set():
                    stream.write(f"\n[runner] timeout after {timeout} s\n")
                    tail.append("AZ_RUNNER_TIMEOUT")
                    return 124, tail
                return rc, tail
    except FileNotFoundError:
        return 127, ["CLI unavailable"]


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def update(**data):
    atomic(STATE / "current.json", json.dumps(data, ensure_ascii=False))


def mark(name, **fields):
    """Best-effort queue-state update; the queue never stops because of it."""
    try:
        import queue_state
        queue_state.record(ROOT, name, **fields)
    except (OSError, ValueError) as error:
        print(f"queue-state: {error}", file=sys.stderr)


def known_agents():
    names = {*AGENTS, "script"}
    try:
        import executors
        names.update(executors.load())
    except (OSError, ValueError):
        pass
    return names


def log(message):
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    with (LOGS / "runner.log").open("a", encoding="utf-8") as stream:
        print(line, file=stream)


def log_event(kind, **fields):
    try:
        log("AZ_EVENT " + json.dumps({"kind": kind, **fields}, ensure_ascii=False, separators=(",", ":")))
    except OSError as error:
        print(f"runner log: {error}", file=sys.stderr)


def task_attempt(path, full, lock_fd, *, finish=False):
    header = read(path).partition("\n\n")[0]
    project = next((line.removeprefix("REPO=") for line in header.splitlines() if line.startswith("REPO=")), "")
    project = Path(project).expanduser().resolve()
    key = hashlib.sha256(os.fsencode(project)).hexdigest()
    import handoff
    try:
        with handoff.task_lock(ROOT, path.stem) as task_lock, \
                (STATE / f"project-{key}.lock").open("a") as lock:
            if not path.is_file():
                return "waiting"
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                mark(path.stem, status="waiting", next_step="another agent works in this project")
                return "waiting"
            if not finish:
                return attempt_locked(path, full, lock_fd, lock.fileno(), task_lock.fileno())
            try:
                outcome = attempt_locked(path, full, lock_fd, lock.fileno(), task_lock.fileno())
            except FileExistsError as error:
                log(f"{path.name}: log collision, task kept pending ({error.filename})")
                return "waiting"
            except (ValueError, subprocess.CalledProcessError, OSError) as error:
                log(f"{path.name}: {error}")
                outcome = "failed"
            if outcome in ("done", "failed"):
                destination = ROOT / outcome / path.name
                if destination.exists():
                    log(f"{path.name}: destination already exists, pending preserved")
                    atomic(STATE / f"{path.stem}.hold", "destination already exists")
                    return "waiting"
                path.rename(destination)
            return outcome
    except handoff.TaskBusy:
        return "waiting"


def prepare_context(name, repo, config, prompt):
    from local_context import digest, prepare

    directory = STATE / "context" / digest(str(repo))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / (digest(name) + ".report")
    logs = []
    agents = known_agents() - {"script"}
    for entry in LOGS.glob("*.log"):
        prefix, agent, attempt = (".." + entry.stem).rsplit(".", 2)
        if prefix == ".." + name and agent in agents and attempt.isdecimal():
            logs.append(entry)
    prior = max(logs, key=lambda entry: entry.stat().st_mtime, default=None)
    result = prepare(STATE, repo, config, prompt, model(), prior)
    atomic(path, json.dumps(result | {"task": name}, ensure_ascii=False, indent=2))
    return result.get("category"), str(path)


def last_attempt(name, counter):
    # Logs survive resets and restoration of older queue state.
    latest = number(counter)
    agents = known_agents()
    for path in LOGS.iterdir():
        prefix, agent, attempt = (".." + path.stem).rsplit(".", 2)
        if prefix == ".." + name and agent in agents and attempt.isdecimal():
            latest = max(latest, int(attempt))
        elif path.name.startswith(name + "."):
            suffix = path.name[len(name) + 1:]
            match = re.fullmatch(r"(\d+)\.(?:recover\.)?verify\.log", suffix)
            if match:
                latest = max(latest, int(match[1]))
    return latest


def candidates_for(name, config, target, category, override_order, deterministic):
    """[(executor id, backend, registry entry)] in try order.

    Legacy tasks retain their category preferences until an explicit order is saved.
    """
    import executors
    import handoff
    forced = handoff.forced(ROOT, name)
    pipeline = bool(config.get("ROLE") or config.get("EXECUTOR") or forced)
    if deterministic:
        return False, [("script", "script", None)]
    registry = executors.load()
    critical = config.get("CRITICAL") == "yes"
    if not pipeline:
        task_order = config.get("ORDER")
        profile = executors.active_profile()
        legacy = (agent_order(override_order, registry)
                  if override_order and target == "auto" and not (profile and profile["order"]) else None)
        saved_order = (profile and profile["order"]) or executors.read_document(executors.registry_path()).get("order")
        order = ([target] if target != "auto" else agent_order(task_order, registry) if task_order
                 else executors.ordered(registry, legacy))
        allowed_local = config.get("LOCAL_OK") == "yes" and not critical
        if target == "auto" and not override_order and not saved_order:
            preferred = {"architecture": "claude", "development": "codex",
                         "testing": "codex", "routine": "qwen"}.get(category)
            if preferred in order:
                order.remove(preferred)
                order.insert(0, preferred)
        choices = []
        for ident in order:
            entry = registry[ident]
            if not executors.enabled(ident, entry) or entry.get("kind") == "images":
                continue
            if entry["local"] and ident != target and not allowed_local:
                continue
            if entry["paid"] and executors.runnable(ident, entry, None, critical):
                continue
            choices.append((ident, entry["backend"], entry))
        return False, choices
    if forced and forced not in registry:
        forced = None
    executor = config.get("EXECUTOR") or (target if target != "auto" else "auto")
    role = config.get("ROLE") or None
    fallback = [part for part in config.get("FALLBACK", "").split(",") if part.strip()]
    ids = executors.order_for(role, executor, [part.strip() for part in fallback],
                              critical=config.get("CRITICAL") == "yes",
                              allow_weak=config.get("ALLOW_WEAK") == "yes", forced=forced,
                              registry=registry, listed_only=config.get("EXECUTOR_LIST_ONLY") == "yes")
    return True, [(ident, registry[ident]["backend"], registry[ident]) for ident in ids]


def attempt_locked(path, full, lock_fd, project_fd, task_fd=None):
    name = path.stem
    receipt = STATE / f"{name}.verified"
    task_text = read(path)
    if read(receipt) == hashlib.sha256(task_text.encode()).hexdigest():
        return "done"
    header, _, prompt = task_text.partition("\n\n")
    config = dict(line.split("=", 1) for line in header.splitlines() if "=" in line)
    if config.get("REMOTE") == "local":
        full = False
    repo = Path(config.get("REPO", "")).expanduser().resolve()
    target = config.get("AGENT", "auto")
    output = config.get("OUTPUT")
    verify = config.get("VERIFY", os.getenv("VERIFY_CMD", ""))
    deterministic = target == "script"
    import executors
    if not config.get("REPO") or not prompt or (target not in ("auto", "script") and target not in executors.load()):
        raise ValueError("invalid REPO, AGENT or prompt")
    if git(repo, "rev-parse", "--is-inside-work-tree") != "true":
        raise ValueError("REPO must be a Git worktree")
    if not (output or verify):
        raise ValueError("set OUTPUT or VERIFY to define completion")
    if output:
        output = repo / Path(output).expanduser()

    from decisions import blocking

    hold_path = STATE / f"{name}.hold"
    hold = read(hold_path)
    if not hold_path.exists() or re.fullmatch(r"(?:decision: )?D-[0-9]{3,}", hold.strip()):
        decision = blocking(repo, name, hold.strip().removeprefix("decision: "))
        if decision:
            hold = f"decision: {decision}"
            atomic(hold_path, hold)
        elif hold:
            hold_path.unlink(missing_ok=True)
    if hold_path.exists():
        mark(name, status="paused" if hold.startswith("paused") else "blocked",
             next_step=hold or "on hold")
        return "waiting"
    dependencies = config.get("REQUIRES", "").split()
    if any(Path(item).name != item for item in dependencies):
        raise ValueError("REQUIRES must list queue task names")
    missing = [item for item in dependencies if not (ROOT / "done" / f"{item}.md").is_file()]
    if missing:
        failed = [item for item in missing if (ROOT / "failed" / f"{item}.md").is_file()]
        mark(name, status="blocked" if failed else "waiting",
             next_step=(f"dependency failed: {', '.join(failed)}" if failed
                        else f"waiting for: {', '.join(missing)}"))
        return "waiting"
    question = config.get("CONFIRM")
    if question and not (STATE / f"{name}.confirmed").exists():
        import queue_state
        queue_state.ask(ROOT, name, question)
        log(f"{name}: waiting for confirmation: {question}")
        return "waiting"
    category = config.get("CATEGORY")
    context_path = None
    if executors.enabled("qwen", executors.load()["qwen"]) and (config.get("LOCAL_CONTEXT") == "yes" or
                                  config.get("PUBLIC_TOPIC") or config.get("DOCS")):
        heartbeat("preparing context", task=name, project=str(repo))
        try:
            suggested, context_path = prepare_context(name, repo, config, prompt)
        except (OSError, ValueError) as error:
            log(f"{name}: local context unavailable ({type(error).__name__})")
        else:
            category = category or suggested
    override_order = config.get("ORDER") or local_config("AGENT_ORDER", "")
    pipeline, allowed = candidates_for(name, config, target, category, override_order, deterministic)
    import handoff
    sticky = handoff.forced(ROOT, name) if pipeline else None
    timeout = config.get("TIMEOUT_MIN", "")
    if timeout and (not timeout.isdecimal() or not 1 <= int(timeout) <= 1440):
        raise ValueError("TIMEOUT_MIN must be 1..1440")
    rules = handoff.parse_rules(config.get("HANDOFF_ON", handoff.DEFAULT_RULES if pipeline else ""))
    if deterministic:
        script = (repo / config.get("SCRIPT", "")).resolve()
        if not script.is_relative_to(repo) or not script.is_file() or not os.access(script, os.X_OK):
            raise ValueError("SCRIPT must name a reviewed executable within REPO")
    preferences = executors.preferences()
    if (target == "auto" or pipeline) and not executors.auto_switch():
        allowed = allowed[:1]
    now = int(time.time())
    failures = STATE / f"{name}.failures"
    eligible = []

    def argv_for(ident, backend, entry):
        if deterministic:
            return [str(script)]
        if backend == "command":
            override = os.getenv(f"{ident.upper().replace('-', '_')}_CMD")
            return shlex.split(override) if override else list(entry.get("argv") or [])
        from agent_registry import codex_options
        if backend == "api":
            return ["codex", "exec", *codex_options(entry), "--sandbox", "workspace-write", "-m", entry["model"]]
        options = dict(config)
        model_field = f"{backend.upper()}_MODEL"
        if entry.get("model"):
            options.setdefault(model_field, entry["model"])
        argv = command(backend, full, options)
        if backend == "qwen" and not os.getenv("QWEN_CMD"):
            argv += codex_options(entry)
        return argv

    switch_reason = None
    for candidate, backend, entry in allowed:
        if number(STATE / f"{backend}.blocked") > now or number(STATE / f"{candidate}.blocked") > now:
            if pipeline and candidate == sticky:
                # The assigned executor is cooling down (possibly because of another
                # task): switch only when the task's rules allow it, otherwise wait.
                why = read(STATE / f"{backend}.reason") or read(STATE / f"{candidate}.reason") or "quota"
                if not rules.get(why):
                    break
                switch_reason = f"automatic: {why} reported for {candidate}"
            continue
        if number(STATE / f"{name}.{candidate}.retry") > now:
            if pipeline and candidate == sticky:
                # Keep the assigned executor until a switch rule fires.
                break
            continue
        argv = argv_for(candidate, backend, entry)
        if not argv:
            if pipeline and candidate == sticky:
                switch_reason = f"automatic: {candidate} is not configured"
            continue
        options = {"QWEN_MODEL": config.get("QWEN_MODEL") or (entry or {}).get("model")}
        if backend == "qwen" and not os.getenv("QWEN_CMD") and not os.getenv(f"{candidate.upper()}_CMD"):
            if not shutil.which("codex"):
                continue
            if not qwen_ready(options):
                from local_context import ensure
                try:
                    ensure("model")
                except (OSError, ValueError, subprocess.SubprocessError):
                    atomic(STATE / f"{name}.{candidate}.retry", now + 120)
                    continue
                if not qwen_ready(options):
                    continue
        elif not shutil.which(argv[0]):
            if pipeline and candidate == sticky:
                switch_reason = f"automatic: {candidate} CLI unavailable"
            continue
        key_env = (entry or {}).get("api_key_env")
        api_credential = None
        if key_env:
            key = executors.key_for(entry)
            if not key or any(key in argument for argument in argv):
                continue
            api_credential = (key_env, key)
        eligible.append((candidate, backend, entry, argv, api_credential))
        break

    attempts = STATE / f"{name}.attempts"
    previous = last_attempt(name, attempts)
    def unavailable():
        retry_at = [number(STATE / f"{backend}.blocked") for _, backend, _ in allowed] + \
            [number(STATE / f"{name}.{ident}.retry") for ident, _, _ in allowed]
        upcoming = [value for value in retry_at if value > now]
        mark(name, status="waiting",
             next_step=(f"no executor available; next retry {iso(min(upcoming))}" if upcoming
                        else "no enabled executor for this role"))
        return "waiting"

    maximum = preferences.get("max_attempts")
    spent = previous - number(STATE / f"{name}.attempt-baseline")
    exhausted = (maximum is not None and spent >= maximum) or number(failures) >= (
        maximum if maximum is not None else MAX_FAILURES)
    if not eligible and not (maximum is not None and exhausted) and not (previous and verify):
        return unavailable()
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

    fds = tuple(fd for fd in (lock_fd, project_fd, task_fd) if fd is not None)

    def run_attempt(command, attempt_log, limit=None, api_credential=None, entry=None):
        try:
            return run(command, repo, attempt_log, *fds, timeout=limit, api_credential=api_credential, entry=entry)
        except KeyboardInterrupt:
            record(f"STOP: interrupted; task kept pending; {attempt_log}")
            raise

    recovered_log = LOGS / f"{name}.{previous}.recover.verify.log"
    if previous and verify and (not output or (output.is_file() and output.stat().st_size)) and not recovered_log.exists():
        rc, _ = run_attempt(["bash", "-c", verify], recovered_log)
        if rc == 0:
            record(f"DONE: recovered verified output from attempt {previous}; {recovered_log}")
            atomic(receipt, hashlib.sha256(task_text.encode()).hexdigest())
            mark(name, status="done", next_step="—")
            return "done"
    if exhausted:
        mark(name, status="failed", next_step=f"az-agents runner retry {name}")
        return "failed"
    if not eligible:
        return unavailable()
    agent, backend, entry, agent_argv, api_credential = eligible[0]
    if pipeline and sticky != agent:
        if sticky and switch_reason:
            try:
                handoff.snapshot(ROOT, repo, name, sticky, agent, switch_reason)
            except OSError as error:
                log(f"{name}: handoff snapshot failed ({type(error).__name__})")
        handoff.assign(ROOT, name, agent)
        sticky = agent
    attempt = previous + 1
    from skill_kit import render
    skill_names = config["SKILL_NAMES"].split(",") if config.get("SKILL_NAMES") else None
    skill_context = "" if deterministic or (backend in ("api", "command") and skill_names is None) else render(
        "codex" if backend in ("api", "command") else backend, repo, category or "", names=skill_names,
        automatic=config.get("SKILLS") == "auto")
    atomic(attempts, attempt)
    logfile = LOGS / f"{name}.{agent}.{attempt}.log"
    heartbeat("running", task=name, project=str(repo), agent=agent, attempt=attempt,
              stage=config.get("STAGE", name), started_at=int(time.time()), log=str(logfile), context=context_path)
    mark(name, status="running", executor=agent, attempt=attempt, role=config.get("ROLE"),
         started_at=iso(time.time()), log=str(logfile),
         next_step=f"{agent} attempt {attempt} in progress")
    log(f"{name}: {agent}, attempt {attempt}, {repo}")
    if context_path:
        log(f"{name}: local advisory context {context_path}")
    remote = "Do not push or alter remote state."
    never = "Never change visibility or permissions, rewrite history, deploy, or expose secrets."
    if full and backend in ("claude", "codex") and config.get("REMOTE") == "private":
        remote = (
            "You may perform only the operator-approved operations on explicitly named private "
            "repositories in this task, after verifying access, privacy, licenses and required checks."
        )
    elif full and backend in ("claude", "codex") and config.get("REMOTE") == "approved":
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
    snapshot_file = az / f"{name}.handoff.md"
    if snapshot_file.is_file():
        full_prompt = (f"A previous executor handed this task over. Read {snapshot_file} first "
                       "and continue from its next step.\n\n") + full_prompt
    if skill_context:
        full_prompt += "\n\nOptional project guidance:\n" + skill_context
    invocation = agent_argv if deterministic else agent_argv + [full_prompt]
    if output and output.is_relative_to(az):
        output.parent.mkdir(parents=True, exist_ok=True)
    if api_credential and api_credential[1] in full_prompt:
        raise ValueError("The task contains the selected API key. Remove it before running the task.")
    started = time.monotonic()
    rc, tail = run_attempt(invocation, logfile, int(timeout) * TIMEOUT_UNIT if timeout else None,
                           api_credential, entry)
    if decision := blocking(repo, name):
        atomic(hold_path, f"decision: {decision}")
        mark(name, status="blocked", next_step=f"decision: {decision}")
        log_event("attempt", task=name, agent=agent, attempt=attempt, seconds=round(time.monotonic() - started))
        record(f"HOLD: {decision}; {logfile}")
        return "waiting"
    now = int(time.time())
    if rc == 124 and tail and tail[-1] == "AZ_RUNNER_TIMEOUT":
        kind, retry, reset = "timeout", now + POLL, None
    elif deterministic:
        kind, retry, reset = ("execution", now + POLL, None) if rc else ("ok", 0, None)
    else:
        kind, retry, reset = classify(tail, rc, now, include_reset=True,
                                      markers=entry.get("limit_markers", ()),
                                      cooldown=preferences.get("cooldown_seconds"))
    if kind == "ok":
        if output and (not output.is_file() or not output.stat().st_size):
            kind = "verification"
        if kind == "ok" and verify:
            rc, _ = run_attempt(["bash", "-c", verify], LOGS / f"{name}.{attempt}.verify.log")
            if rc:
                kind = "verification"
    log_event("attempt", task=name, agent=agent, attempt=attempt, seconds=round(time.monotonic() - started))
    if entry and entry.get("paid"):
        # Paid adapters may emit a documented billing receipt. Never infer cost from tokens.
        for line in reversed(tail):
            receipt_line = re.fullmatch(r"AZ_RUNNER_COST ([A-Z]{3}) (\d{1,12}(?:\.\d{1,12})?)", line.strip())
            if receipt_line:
                log_event("cost", task=name, agent=agent, currency=receipt_line[1], amount=receipt_line[2])
                break
    if kind == "ok" and not deterministic:
        for key in {agent, backend} if backend in AGENTS else {agent}:
            if read(STATE / f"{key}.reason") == "quota":
                log_event("available", agent=key)
            atomic(STATE / f"{key}.available", int(time.time()))
            (STATE / f"{key}.reason").unlink(missing_ok=True)
            (STATE / f"{key}.blocked").unlink(missing_ok=True)
    if kind == "ok":
        record(f"DONE: {agent}; completion checks passed; {logfile}")
        atomic(receipt, hashlib.sha256(task_text.encode()).hexdigest())
        mark(name, status="done", executor=agent, attempt=attempt, finished_at=iso(time.time()),
             next_step="—")
        return "done"
    executor_failures = STATE / f"{name}.{agent}.failures"
    if not deterministic and kind in ("quota", "auth", "network"):
        observe(backend if backend in AGENTS else agent, kind, retry, reset)
        if kind == "quota" and retry <= now + 1:
            atomic(STATE / f"{name}.{agent}.retry", now + max(2, POLL))
    else:
        atomic(failures, number(failures) + 1)
        atomic(executor_failures, number(executor_failures) + 1)
        atomic(STATE / f"{name}.{agent}.retry", retry or int(time.time()) + POLL)
    record(f"STOP: {agent}; {kind}; rc={rc}; {logfile}")
    next_step = f"retry with {agent} after {iso(retry or now + POLL)}"
    if pipeline and handoff.should_switch(rules, kind, number(executor_failures)):
        others = [ident for ident, other_backend, _ in allowed if ident != agent]
        ready = [ident for ident in others
                 if number(STATE / f"{dict((i, b) for i, b, _ in allowed)[ident]}.blocked") <= now]
        target = (ready or others or [None])[0]
        reason = f"automatic: {kind}" + (f" after {number(executor_failures)} failures"
                                         if kind in ("execution", "verification") else "")
        try:
            handoff.snapshot(ROOT, repo, name, agent, target, reason)
        except OSError as error:
            log(f"{name}: handoff snapshot failed ({type(error).__name__})")
        if target:
            handoff.assign(ROOT, name, target)
            next_step = f"handed over to {target} ({reason})"
        else:
            next_step = f"no other executor; retry with {agent} ({reason})"
    mark(name, status="waiting", executor=agent, attempt=attempt, last_result=kind, next_step=next_step)
    return "retry"


def observe(agent, kind, retry, reset):
    atomic(STATE / f"{agent}.reason", kind)
    atomic(STATE / f"{agent}.blocked", retry)
    if kind == "quota":
        log_event("limit", agent=agent, retry_at=iso(retry), seconds=max(0, retry - int(time.time())))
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
    from agent_registry import readiness
    import executors
    registry = executors.load()
    now = time.time()
    agents = []
    for agent in executors.ordered(registry):
        entry = registry[agent]
        if entry.get("kind") == "images":
            continue
        active = readiness(agent, entry)
        until = number(STATE / f"{agent}.blocked")
        if active != "ready":
            state = active
        elif until > now:
            state = read(STATE / f"{agent}.reason") or "quota"
        elif current.get("status") == "running" and current.get("agent") == agent and running:
            state = "running"
        elif number(STATE / f"{agent}.available"):
            state = "ok"
        elif entry["backend"] == "qwen":
            state = "ok" if qwen_ready({"QWEN_MODEL": entry.get("model")}) else "unavailable"
        else:
            state = "unknown"
        agents.append({
            "id": agent, "enabled": active == "ready", "state": state,
            "name": entry.get("title", agent), "paid": entry["paid"],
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
        "tasks": task_states(),
    }


def task_states():
    try:
        import queue_state
        return queue_state.load(ROOT)["tasks"]
    except (OSError, ValueError):
        return {}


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
    from agent_registry import readiness
    import executors
    registry = executors.load()
    for agent in executors.ordered(registry):
        if registry[agent].get("kind") == "images":
            continue
        available_state = readiness(agent, registry[agent])
        until = number(STATE / f"{agent}.blocked")
        reason = read(STATE / f"{agent}.reason")
        available = number(STATE / f"{agent}.available")
        recovery = number(STATE / f"{agent}.recovery")
        observed = f"available at {datetime.fromtimestamp(available).astimezone().isoformat(timespec='seconds')}" if available else "unknown"
        if available_state != "ready":
            observed = "disabled" if available_state == "off" else available_state
        elif until > time.time():
            observed = f"{reason or 'quota'}; retry {datetime.fromtimestamp(until).astimezone().isoformat(timespec='seconds')}"
            if recovery:
                observed += f"; reported reset {datetime.fromtimestamp(recovery).astimezone().isoformat(timespec='seconds')}"
        print(f"{agent}: {observed}")

def retry_task(name):
    import handoff

    src = ROOT / "failed" / f"{name}.md"
    dst = ROOT / "pending" / src.name
    try:
        with handoff.task_lock(ROOT, name):
            if not src.is_file() or dst.exists():
                raise ValueError("Task must exist only in failed.")
            for item in (f"{name}.failures", f"{name}.verified",
                         *(f"{name}.{agent}.{kind}" for agent in known_agents()
                           for kind in ("retry", "failures"))):
                (STATE / item).unlink(missing_ok=True)
            attempts = STATE / f"{name}.attempts"
            atomic(STATE / f"{name}.attempt-baseline", last_attempt(name, attempts))
            src.rename(dst)
            mark(name, status="pending", next_step="retry requested")
    except (ValueError, handoff.TaskBusy) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def main(argv=None):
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
    args = parser.parse_args(argv)
    os.umask(0o077)
    for folder in ("pending", "done", "failed", "state", "logs"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
    if args.order:
        import executors
        registry = executors.load()
        legacy = local_config("AGENT_ORDER", "")
        try:
            order = executors.ordered(registry, agent_order(legacy, registry) if legacy else None)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 2
        for agent in order:
            if executors.enabled(agent, registry[agent]):
                print(agent)
        return 0
    if args.qwen_ready:
        import executors
        return 0 if qwen_ready({"QWEN_MODEL": executors.load()["qwen"].get("model")}) else 1
    if args.observe:
        agent, filename, rc = args.observe
        import executors
        entry = executors.load().get(agent)
        if entry is None or not Path(filename).is_file():
            return 1
        with Path(filename).open("rb") as stream:
            stream.seek(max(0, Path(filename).stat().st_size - 65536))
            lines = stream.read().decode(errors="replace").splitlines()
        kind, retry, reset = classify(lines, int(rc), int(time.time()), include_reset=True,
                                      markers=entry.get("limit_markers", ()),
                                      cooldown=executors.preferences().get("cooldown_seconds"))
        if kind not in ("quota", "auth", "network") or (agent == "qwen" and kind != "quota"):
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
    if args.action == "retry":
        if not args.task or Path(args.task).name != args.task or args.task.startswith("."):
            parser.error("retry requires --task NAME")
        return retry_task(args.task)
    with (STATE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Runner already active")
            return 1
        try:
            from schedule import release_due

            while True:
                if not paused():
                    try:
                        for name in release_due(ROOT):
                            log_event("scheduled", task=name)
                    except (OSError, ValueError, KeyError, TypeError):
                        log("Schedule could not be read or queued. Check state/schedule.json.")
                pending = list((ROOT / "pending").glob("*.md"))
                try:
                    import queue_state
                    pending.sort(key=queue_state.sort_key(ROOT))
                except (OSError, ValueError, TypeError):
                    pending.sort()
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
                    outcome = task_attempt(path, args.full, lock.fileno(), finish=True)
                    if outcome in ("done", "failed"):
                        if outcome == "failed":
                            mark(path.stem, status="failed", finished_at=iso(time.time()),
                                 next_step=f"az-agents runner retry {path.stem}")
                        log_event("completed", task=path.stem, outcome=outcome)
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
