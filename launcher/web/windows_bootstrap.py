"""Stable Windows entry point for the app selected by WSL's current symlink."""
import ctypes
import json
from pathlib import Path, PurePosixPath
import subprocess

HERE = Path(__file__).resolve().parent


def main():
    try:
        config = json.loads((HERE / "launcher.json").read_text(encoding="utf-8"))
        script = PurePosixPath(config["runtime"]) / "launcher/web/app.py"
        if not script.is_absolute():
            raise ValueError("The launcher runtime must be an absolute WSL path.")
        command = ["wsl.exe"]
        if config.get("distro"):
            command += ["-d", config["distro"]]
        if config.get("user"):
            command += ["-u", config["user"]]
        source = subprocess.check_output(command + ["--exec", "cat", "--", str(script)],
                                         stderr=subprocess.PIPE, timeout=45, creationflags=0x08000000)
        app = compile(source, str(script), "exec")
    except (KeyError, OSError, TypeError, ValueError, SyntaxError, subprocess.SubprocessError) as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "AZ AI Center (new)", 0x10)
        return 1
    # Keep the Windows Launcher configuration, icon and Python environment beside
    # the shortcut, including when the selected app predates the updater.
    exec(app, {"__name__": "__main__", "__file__": str(HERE / "app.py")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
