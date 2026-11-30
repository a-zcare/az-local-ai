"""Save and restore local queues and stack services for az-agents."""
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from status import CONFIG, HERE, runner_homes

SESSION = CONFIG / "session.json"
STACK = HERE / "stack/control.sh"
OPENER = build_opener(ProxyHandler({}))
OLLAMA_PORT = int(os.getenv("AZ_OLLAMA_PORT", "11434"))


def save(data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CONFIG, delete=False) as stream:
        path = Path(stream.name)
        try:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
            path.replace(SESSION)
        finally:
            path.unlink(missing_ok=True)


def stack(action, *args):
    result = subprocess.run(["bash", STACK, action, *args], check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"Stack action {action} failed.")
    return result.stdout.splitlines()


def ollama(path, data=None):
    request = Request(f"http://127.0.0.1:{OLLAMA_PORT}/api/{path}",
                      data=json.dumps(data).encode() if data is not None else None,
                      headers={"Content-Type": "application/json"})
    with OPENER.open(request, timeout=10) as response:
        return json.load(response)


def unload_models():
    try:
        models = ollama("ps")["models"]
    except URLError as error:
        if getattr(error.reason, "errno", None) == errno.ECONNREFUSED:
            return
        raise
    for model in models:
        ollama("generate", {"model": model["name"], "keep_alive": 0})
    if ollama("ps")["models"]:
        raise RuntimeError("Ollama still has models loaded. Close active inference clients and retry.")


def active(home):
    with (home / "state/lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def tmux_session(proc):
    environ = (proc / "environ").read_bytes()
    settings = dict(line.split(b"=", 1) for line in environ.split(b"\0") if b"=" in line)
    socket = os.fsdecode(settings.get(b"TMUX", b"")).split(",", 1)[0]
    pane = os.fsdecode(settings.get(b"TMUX_PANE", b""))
    if not socket or not re.fullmatch(r"%[0-9]+", pane):
        return None
    result = subprocess.run(["tmux", "-S", socket, "display-message", "-p", "-t", pane,
                             "#{pane_pid}\t#{session_name}"], text=True, capture_output=True, timeout=5)
    if result.returncode or "\t" not in result.stdout:
        return None
    pane_pid, name = result.stdout.rstrip("\n").split("\t", 1)
    if pane_pid == proc.name:
        return {"socket": socket, "name": name}
    # A process launched from an interactive terminal can inherit TMUX_PANE.
    # Only the dedicated queue wrapper belongs to a runner-owned session.
    wrapper = (Path("/proc") / pane_pid / "cmdline").read_bytes()
    if b"/.run-inner.sh" in wrapper and os.readlink(proc / "fd/0").startswith("/dev/pts/"):
        return {"socket": socket, "name": name}
    return None


def runner_owner(home, *, interrupt=False):
    """Use a pidfd and the queue's actual flock owner, including older runner versions."""
    for _ in range(20):
        if not active(home):
            return None
        fd = None
        try:
            state = json.loads((home / "state/current.json").read_text())
            pid = int(state["pid"])
            fd = os.pidfd_open(pid)
            proc = Path("/proc") / str(pid)
            argv = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
            lock = (home / "state/lock").stat()
            owns = False
            for info in (proc / "fdinfo").iterdir():
                candidate = proc / "fd" / info.name
                try:
                    with info.open() as stream:
                        content = stream.read()
                    owns = (os.path.samestat(lock, candidate.stat()) and
                            re.search(rf"^lock:.*\bFLOCK\s+ADVISORY\s+WRITE\s+{pid}\s",
                                      content, re.MULTILINE))
                except FileNotFoundError:
                    continue
                if owns:
                    break
            if owns and len(argv) >= 2 and Path(os.fsdecode(argv[1])).name == "runner.py":
                if interrupt:
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                    return None
                return {"args": [os.fsdecode(arg) for arg in argv[2:]],
                        "tmux": tmux_session(proc)}
        except (OSError, ValueError, KeyError):
            pass
        finally:
            if fd is not None:
                os.close(fd)
        time.sleep(0.1)
    raise RuntimeError(f"Cannot verify the runner holding the queue lock for {home}.")


def wait_stopped(home):
    for _ in range(120):
        if not active(home):
            return
        time.sleep(0.1)
    raise RuntimeError(f"Runner is still stopping for {home}. Retry Stop all.")


def restore_runner(home, invocation):
    if invocation is None or active(home):
        return
    options = invocation["args"]
    # Only the runner's supported run flags are accepted, and no command line is
    # passed through a shell. The saved invocation preserves task/permission mode.
    pattern = r"(?:--full|--once|--task(?:=[^\x00\n]+|\x00[^\x00\n]+))"
    args = "\x00".join(options)
    if args and not re.fullmatch(rf"{pattern}(?:\x00{pattern})*", args):
        raise RuntimeError(f"Unrecognized runner options for {home}.")
    command = [sys.executable, str(HERE / "runner.py"), *options]
    env = os.environ | {"RUNNER_HOME": str(home)}
    proc = None
    terminal = invocation.get("tmux")
    if terminal:
        tmux = ["tmux", "-S", terminal["socket"]]
        # Never replace an occupied pane. A dedicated runner session normally
        # disappears as soon as the old runner exits.
        for _ in range(20):
            occupied = subprocess.run([*tmux, "has-session", "-t", "=" + terminal["name"]],
                                      env=env, capture_output=True, timeout=5)
            if occupied.returncode:
                break
            time.sleep(0.1)
        if occupied.returncode:
            result = subprocess.run([*tmux, "new-session", "-d", "-s", terminal["name"],
                                     "exec " + shlex.join(["env", f"RUNNER_HOME={home}", *command])],
                                    env=env, text=True, capture_output=True, timeout=5)
            if result.returncode:
                raise RuntimeError(f"Cannot reopen tmux session {terminal['name']} for {home}: {result.stderr.strip()}")
        else:
            terminal = None
    if not terminal:
        with (home / "logs/session-resume.log").open("a") as log:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    env=env, start_new_session=True)
    for _ in range(60):
        if active(home):
            return
        if terminal:
            # A task-specific runner can complete and leave the terminal
            # before the first lock probe.
            if "--once" in options or any(option.startswith("--task") for option in options):
                if json.loads((home / "state/current.json").read_text()).get("status") in ("done", "idle", "paused", "waiting"):
                    return
            time.sleep(0.05)
            continue
        rc = proc.poll()
        if rc is not None:
            if rc == 0 or (rc == 3 and "--once" in options):
                return
            raise RuntimeError(f"Runner exited with status {rc} for {home}. See session-resume.log.")
        time.sleep(0.05)
    raise RuntimeError(f"Runner did not acquire the queue lock for {home}.")


def stop_all(data):
    if data is None:
        queues = [{"home": str(home), "paused": (home / "state/paused").exists(),
                   "invocation": runner_owner(home)} for home in runner_homes()]
        data = {"phase": "stopping", "services": stack("session-snapshot"), "queues": queues}
        save(data)
    if data["phase"] == "stopped":
        return
    if data["phase"] != "stopping":
        raise RuntimeError("Finish Resume all before stopping again.")
    for queue in data["queues"]:
        home = Path(queue["home"])
        (home / "state/session-paused").touch()
        (home / "state/paused").touch()
    for queue in data["queues"]:
        home = Path(queue["home"])
        if queue["invocation"] is None and (invocation := runner_owner(home)) is not None:
            queue["invocation"] = invocation
            save(data)
        runner_owner(home, interrupt=True)
        wait_stopped(home)
    stack("session-stop")
    unload_models()
    data["phase"] = "stopped"
    save(data)


def resume_all(data):
    if data is None:
        return
    if data["phase"] == "stopping":
        raise RuntimeError("Retry Stop all to complete the saved session first.")
    data["phase"] = "resuming"
    save(data)
    stack("session-start", *data["services"])
    for queue in data["queues"]:
        if queue.get("restored"):
            continue
        home = Path(queue["home"])
        pause = home / "state/paused"
        if queue["paused"]:
            pause.touch()
        else:
            pause.unlink(missing_ok=True)
        (home / "state/session-paused").unlink(missing_ok=True)
        restore_runner(home, queue["invocation"])
        queue["restored"] = True
        save(data)
    SESSION.unlink()


def main():
    os.umask(0o077)
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with (CONFIG / "session.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data = json.loads(SESSION.read_text()) if SESSION.exists() else None
            if sys.argv[1:] == ["stop-all"]:
                from models import job_lock
                try:
                    model_lock = job_lock()
                except BlockingIOError:
                    raise RuntimeError("Wait for the current model operation to finish.") from None
                try:
                    stop_all(data)
                finally:
                    os.close(model_lock)
            elif sys.argv[1:] == ["resume-all"]:
                resume_all(data)
            elif sys.argv[1:] == ["stop-runner"]:
                home = Path(os.environ["RUNNER_HOME"]).expanduser().resolve()
                if home not in runner_homes():
                    raise ValueError("Unknown runner queue.")
                runner_owner(home, interrupt=True)
                wait_stopped(home)
            else:
                raise ValueError("Usage: az-agents stop-all|resume-all")
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
