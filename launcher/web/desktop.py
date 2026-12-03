"""Open native terminals and folder dialogs from the loopback launcher."""
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

WEB = Path(__file__).resolve().parent
WSL = os.getenv("WSL_DISTRO_NAME")


def windows_script(script, timeout=30):
    encoding = base64.b64encode(
        ("$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = "
         "[Text.UTF8Encoding]::new($false); " + script).encode("utf-16-le")
    ).decode("ascii")
    return subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-EncodedCommand", encoding],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, check=True).stdout.strip()


def project_path(value):
    if not value.strip():
        value = "~"
    if WSL and re.match(r"^(?:[a-z]:[\\/]|\\\\)", value, re.I):
        unc = re.fullmatch(r"\\\\(?:wsl\$|wsl\.localhost)\\([^\\]+)(\\.*)?", value, re.I)
        if unc:
            if unc[1].casefold() != WSL.casefold():
                raise ValueError("Choose a folder in this WSL distribution.")
            value = (unc[2] or "/").replace("\\", "/")
        else:
            result = subprocess.run(["wslpath", "-u", value], capture_output=True, text=True, timeout=5)
            if result.returncode:
                raise ValueError("Cannot convert the Windows folder to a WSL path.")
            value = result.stdout.strip()
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Enter an existing absolute project folder.")
    return str(path.resolve())


def choose_folder():
    if suppressed("choose-folder", None):
        return ""
    if WSL:
        return windows_script("""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object Windows.Forms.FolderBrowserDialog
try {
    if ($dialog.ShowDialog() -eq 'OK') { $dialog.SelectedPath }
} finally { $dialog.Dispose() }
""", timeout=180)
    commands = (("zenity", "--file-selection", "--directory"), ("kdialog", "--getexistingdirectory", str(Path.home())))
    for command in commands:
        if shutil.which(command[0]):
            result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
            if result.returncode not in (0, 1):
                raise RuntimeError("Folder picker failed. Enter the folder path directly.")
            return result.stdout.strip() if result.returncode == 0 else ""
    raise RuntimeError("No desktop folder picker is available. Enter the folder path directly.")


def startup(action):
    if not WSL:
        import linux_desktop
        return linux_desktop.startup(action)
    script = (WEB / "startup-windows.ps1").read_text(encoding="utf-8")
    return windows_script(f"$action = '{action}';\n{script}")


# Guard against opening real desktop programs from automated runs.
# AZ_NO_DESKTOP_LAUNCH=1 is exported by the runner for every agent and by the test
# harness: launches are recorded instead of opening VS Code, terminals or Explorer.
# Identical launches within LAUNCH_DEDUP_SEC are ignored (double clicks, runaway loops).
LAUNCH_DEDUP_SEC = float(os.environ.get("AZ_LAUNCH_DEDUP_SEC", "15"))
_recent_launches = {}


def _launch_log():
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "az-agents"
    base.mkdir(parents=True, exist_ok=True)
    return base / "desktop-launches.log"


def suppressed(kind, detail):
    """True when this launch must not open a real program (and why it is recorded)."""
    import time
    reason = None
    if os.environ.get("AZ_NO_DESKTOP_LAUNCH") == "1":
        reason = "automated-run"
    else:
        key = json.dumps([kind, detail], sort_keys=True, default=str)
        now = time.monotonic()
        last = _recent_launches.get(key)
        if last is not None and now - last < LAUNCH_DEDUP_SEC:
            reason = "duplicate"
        else:
            _recent_launches[key] = now
    if reason:
        try:
            with _launch_log().open("a", encoding="utf-8") as log:
                log.write(json.dumps({"kind": kind, "detail": detail, "skipped": reason}, default=str) + "\n")
        except OSError:
            pass
        return True
    return False


def open_folder(path):
    if suppressed("open-folder", str(path)):
        return
    if WSL:
        subprocess.Popen(["explorer.exe", "."], cwd=path, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def launch(commands, cwd, *, aider=False):
    if suppressed("launch", {"commands": commands, "cwd": str(cwd), "aider": aider}):
        return
    # Carry the arguments through terminal launchers as one ASCII word. Interactive
    # programs themselves receive an argument vector, including project paths.
    payload = base64.urlsafe_b64encode(json.dumps({
        "commands": commands, "cwd": cwd, "aider": aider,
        "env": {key: os.environ[key] for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "RUNNER_HOME",
                                                 "RUNNER_HOMES", "AZ_LOG_DIR") if key in os.environ},
    }).encode()).decode()
    # A terminal inherits the server's cwd and environment on Linux. In WSL
    # explicitly select the same distro, user, and runtime as the web server.
    if WSL:
        args = ["-d", WSL, "-u", subprocess.check_output(["id", "-un"], text=True).strip(),
                "--exec", "python3", str(WEB / "desktop.py"), payload]
        line = subprocess.list2cmdline(args).replace("'", "''")
        windows_script(f"Start-Process -FilePath wsl.exe -ArgumentList '{line}'")
        return
    options = (
        ("x-terminal-emulator", "-e"),
        ("gnome-terminal", "--"),
        ("konsole", "-e"),
        ("xfce4-terminal", "--execute"),
        ("xterm", "-e"),
    )
    for executable, flag in options:
        if shutil.which(executable):
            subprocess.Popen([executable, flag, sys.executable, str(WEB / "desktop.py"), payload],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return
    raise RuntimeError("No supported desktop terminal is available.")


def run_terminal(payload):
    plan = json.loads(base64.urlsafe_b64decode(payload))
    os.environ.update(plan["env"])
    lock = None
    if plan["aider"]:
        config = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents"
        config.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = (config / "aider.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
    rc = 0
    try:
        for command in plan["commands"]:
            rc = subprocess.call(command, cwd=plan["cwd"])
            if rc:
                break
    except OSError as error:
        print(error, file=sys.stderr)
        rc = 1
    finally:
        if lock:
            lock.close()
    if rc and sys.stdin.isatty():
        try:
            input("Press Enter to close / Enter — закрыть")
        except EOFError:
            pass
    return rc


if __name__ == "__main__":
    raise SystemExit(run_terminal(sys.argv[1]))
