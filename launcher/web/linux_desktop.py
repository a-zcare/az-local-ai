"""Install the native Linux desktop entry and control the optional user service."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

UNIT = "az-ai-center-new.service"
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
DATA = DATA_HOME / "az-ai-center/web"
SHORTCUT = DATA_HOME / "applications/az-ai-center-new.desktop"
SERVICE = CONFIG_HOME / "systemd/user" / UNIT


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(text)
            file.close()
            pending.chmod(0o644)
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def quote(value, desktop=False):
    value = str(value).replace("%", "%%")
    escapes = '\\"$`' if desktop else '\\"'
    value = "".join("\\" + char if char in escapes else char for char in value)
    value = value.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    if desktop:
        value = value.replace("\\", "\\\\")
    return f'"{value}"'


def install(browser_only):
    app = DATA / "current/launcher/web/app.py"
    icon = app.parent / "static/icon.svg"
    python = sys.executable if browser_only else DATA / "desktop-venv/bin/python"
    command = [python, app] + (["--browser"] if browser_only else [])
    write(SHORTCUT, "\n".join((
        "[Desktop Entry]", "Type=Application", "Name=AZ AI Center",
        "Comment=Local AI launcher", "Comment[ru]=Локальный лаунчер ИИ",
        "Exec=" + " ".join(quote(arg, desktop=True) for arg in command),
        "Icon=" + str(icon).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"),
        "Terminal=false", "Categories=Development;", "",
    )))
    environment = (("XDG_DATA_HOME", DATA_HOME), ("XDG_CONFIG_HOME", CONFIG_HOME), ("XDG_STATE_HOME", STATE_HOME))
    write(SERVICE, "\n".join((
        "[Unit]", "Description=AZ AI Center", "PartOf=graphical-session.target",
        "[Service]", *("Environment=" + quote(f"{key}={value}") for key, value in environment),
        "ExecStart=:" + " ".join(quote(arg) for arg in command),
        "[Install]", "WantedBy=graphical-session.target", "",
    )))
    if (SERVICE.parent / "graphical-session.target.wants" / UNIT).is_symlink():
        systemctl("daemon-reload")


def systemctl(*args):
    if not shutil.which("systemctl"):
        return None
    try:
        return subprocess.run(["systemctl", "--user", *args], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return None


def startup(action):
    if not SERVICE.is_file():
        return "startupUnavailable"
    if action != "status":
        manager = systemctl("show", "--property=Version", "--value")
        if manager is None or manager.returncode:
            return "startupUnavailable"
        command = {"on": "enable", "off": "disable"}[action]
        result = systemctl(command, UNIT)
        if result is None or result.returncode:
            return "startupUnavailable"
    result = systemctl("is-enabled", UNIT)
    state = result.stdout.strip() if result is not None else ""
    return {"enabled": "on", "disabled": "off"}.get(state, "startupUnavailable")


def remove():
    if SERVICE.is_file():
        systemctl("disable", "--now", UNIT)
    (SERVICE.parent / "graphical-session.target.wants" / UNIT).unlink(missing_ok=True)
    SERVICE.unlink(missing_ok=True)
    SHORTCUT.unlink(missing_ok=True)
    systemctl("daemon-reload")


if __name__ == "__main__":
    if sys.argv[1:] == ["remove"]:
        remove()
    elif len(sys.argv) == 3 and sys.argv[1] == "install" and sys.argv[2] in {"0", "1"}:
        install(sys.argv[2] == "1")
    else:
        raise SystemExit("Expected install 0|1 or remove.")
