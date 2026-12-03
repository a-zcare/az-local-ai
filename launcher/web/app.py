#!/usr/bin/env python3
"""AZ AI Center (new): window and tray for the local web launcher.

Windows: this file runs with Windows Python (venv made by install-windows.ps1).
The server runs in WSL (`server.py ensure` through wsl.exe) and listens on
127.0.0.1; WSL forwards the connection from the Windows loopback interface.
The window opens the browser address supplied by the server.
Linux: the server runs locally. The window is pywebview (WebView2 / WebKitGTK);
the tray uses pystray on Windows and Ayatana AppIndicator on Linux. Without pywebview the same page opens in an app-style
Edge window (Windows) or the default browser. Closing the window hides it to the
tray; "Quit" in the tray closes the window (the server keeps serving the browser
until `az-agents ui stop`).

    app.py [--view SECTION] [--browser] [--smoke RESULT.json]
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
TITLE = "AZ AI Center (new)"
WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if WINDOWS else 0  # CREATE_NO_WINDOW for wsl.exe


def use_local_venv():
    """Started by the base pythonw.exe (no console): load the libraries from ./venv."""
    venv = HERE / "venv"
    if sys.prefix != sys.base_prefix or not (venv / "pyvenv.cfg").is_file():
        return
    import site
    for packages in (venv / "Lib" / "site-packages", *venv.glob("lib/python3*/site-packages")):
        if packages.is_dir():
            site.addsitedir(str(packages))


def detach_console():
    """If a console was attached anyway, release it so that closing it cannot close the window."""
    if WINDOWS:
        import ctypes
        if ctypes.windll.kernel32.GetConsoleWindow():
            ctypes.windll.kernel32.FreeConsole()


use_local_venv()

# ---- One instance per user -------------------------------------------------------------
# A second launch must not add another window and tray icon: it asks the running copy to
# show its window (request file) and exits. If the running copy does not pick the request
# up within a few seconds, the user is told that AZ AI Center (new) is already running.
def _instance_dir():
    if WINDOWS:
        return HERE
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home() / ".cache") / "az-ai-center"
    base.mkdir(parents=True, exist_ok=True)
    return base


SHOW_REQUEST = "show-request.json"
_instance_handle = None


def acquire_single_instance():
    """True if this process is the only launcher; keeps the lock for the process lifetime."""
    global _instance_handle
    if WINDOWS:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, "Local\\AZAICenterNew-" + os.environ.get("USERNAME", "user"))
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _instance_handle = handle
        return True
    import fcntl
    lock = open(_instance_dir() / "launcher.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return False
    _instance_handle = lock
    return True


def ask_running_instance(view):
    """Ask the running launcher to show itself; False if it did not answer."""
    request = _instance_dir() / SHOW_REQUEST
    request.write_text(json.dumps({"view": view or ""}), encoding="utf-8")
    for _ in range(25):
        time.sleep(0.2)
        if not request.exists():
            return True
    return False


def watch_show_requests(window, base, state):
    """Running copy: bring the window back when another launch asks for it."""
    request = _instance_dir() / SHOW_REQUEST
    try:
        request.unlink()
    except OSError:
        pass

    def loop():
        while not state["quitting"]:
            if request.exists():
                try:
                    view = json.loads(request.read_text(encoding="utf-8")).get("view") or ""
                except (OSError, ValueError):
                    view = ""
                try:
                    if view and str(view).isalnum():
                        window.load_url(section_url(base, view))
                    window.show()
                    window.restore()
                    window.on_top = True   # bring to the foreground, then behave normally again
                    time.sleep(0.3)
                    window.on_top = False
                except Exception:  # window is closing
                    pass
                try:
                    request.unlink()  # acknowledge only after the window was shown
                except OSError:
                    pass
            time.sleep(0.4)

    threading.Thread(target=loop, daemon=True).start()


def tell_already_running():
    message = "AZ AI Center (new) is already running. Open it from the tray icon.\n\nAZ AI Center (new) уже запущен — откройте его через значок в трее."
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x40)
    else:
        print(message, file=sys.stderr)



def settings():
    """launcher.json next to app.py on Windows: {distro, user, runtime}."""
    try:
        return json.loads((HERE / "launcher.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ensure_server():
    if WINDOWS:
        conf = settings()
        runtime = conf.get("runtime")
        if not runtime:
            raise RuntimeError("launcher.json is missing; reinstall AZ AI Center (new) from WSL")
        command = ["wsl.exe"]
        if conf.get("distro"):
            command += ["-d", conf["distro"]]
        if conf.get("user"):
            command += ["-u", conf["user"]]
        command += ["--exec", "python3", f"{runtime}/launcher/web/server.py", "ensure"]
    else:
        command = [sys.executable, str(HERE / "server.py"), "ensure"]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise RuntimeError((proc.stderr or proc.stdout or "server did not answer").strip()[-500:]) from None
    if "url" not in data:
        raise RuntimeError(data.get("error", "server did not start"))
    return data["url"]


def section_url(base, view):
    return f"{base}&view={view}&solo=1"


def open_app_window(url):
    """Fallback without pywebview: Edge app window on Windows, else the default browser."""
    if WINDOWS:
        for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
            edge = Path(root or "") / "Microsoft/Edge/Application/msedge.exe"
            if root and edge.is_file():
                subprocess.Popen([str(edge), f"--app={url}"], creationflags=NO_WINDOW)
                return
    webbrowser.open(url)


class Api:
    """Exposed to the page as window.pywebview.api."""

    def __init__(self, base):
        self._base = base
        self._window = None

    def choose_gguf(self):
        import webview
        current = urlsplit(self._window.get_current_url() or "")
        base = urlsplit(self._base)
        if (current.scheme, current.netloc) != (base.scheme, base.netloc):
            return None
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN, file_types=("GGUF models (*.gguf)",),
        )
        return str(files[0]) if files else None

    def open_window(self, view, title=""):
        import webview
        if not str(view).isalnum():
            return False
        api = Api(self._base)
        api._window = webview.create_window(
            f"{title or view} — {TITLE}", section_url(self._base, view), js_api=api,
            width=1100, height=760, min_size=(480, 420),
        )
        return True


def start_windows_tray(window, base, state):
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return None
    icon_file = HERE / "az-agents.ico"
    image = Image.open(icon_file) if icon_file.is_file() else Image.new("RGB", (64, 64), "#1d4ed8")

    def show(*_):
        window.show()
        window.restore()

    def quit_app(icon, *_):
        state["quitting"] = True
        icon.stop()
        window.destroy()

    tray = pystray.Icon("az-ai-center-new", image, TITLE, menu=pystray.Menu(
        pystray.MenuItem("Open", show, default=True),
        pystray.MenuItem("Open in browser", lambda *_: webbrowser.open(base)),
        pystray.MenuItem("Quit", quit_app)))
    threading.Thread(target=tray.run, daemon=True).start()
    return tray


def start_linux_tray(window, base, state):
    import gi
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as Indicator, Gtk

    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        lang = json.loads((config / "az-agents/ui.json").read_text(encoding="utf-8")).get("lang")
    except (OSError, ValueError, AttributeError):
        lang = None
    translations = json.loads((HERE / f"static/i18n/{'ru' if lang == 'ru' else 'en'}.json").read_text(encoding="utf-8"))

    def show():
        window.show()
        window.restore()

    def quit_app():
        state["quitting"] = True
        window.destroy()

    tray = Indicator.Indicator.new("az-ai-center-new", str(HERE / "static/icon.svg"),
                                   Indicator.IndicatorCategory.APPLICATION_STATUS)
    menu = Gtk.Menu()
    for key, command in (("open", show), ("browser", lambda: webbrowser.open(base)), ("quit", quit_app)):
        item = Gtk.MenuItem.new_with_label(translations[f"tray.{key}"])
        item.connect("activate", lambda _, action=command: action())
        menu.append(item)
    menu.show_all()
    tray.set_menu(menu)
    tray.set_status(Indicator.IndicatorStatus.ACTIVE)

    def connection_changed(_, connected):
        state["tray_connected"] = connected
        if not connected and not state["quitting"]:
            show()

    tray.connect("connection-changed", connection_changed)
    state["tray_connected"] = bool(tray.get_property("connected"))
    state["tray"] = tray


def run_window(base, view, smoke):
    import webview
    url = section_url(base, view) if view else base
    # pywebview 6.2.1 uses new Function for exposed methods, which WebKit blocks under CSP.
    api = Api(base) if WINDOWS else None
    window = webview.create_window(TITLE, url, js_api=api, width=1280, height=800, min_size=(480, 420))
    if api is not None:
        api._window = window
    state = {"quitting": False, "tray": None, "tray_connected": False}

    def tray_visible():
        return bool(state["tray"] and state["tray"].visible) if WINDOWS else state["tray_connected"]

    def on_closing():
        if tray_visible() and not state["quitting"]:
            window.hide()  # minimise to tray instead of exiting
            return False
        return True

    def on_minimized():
        if tray_visible():
            window.hide()

    window.events.closing += on_closing
    window.events.minimized += on_minimized

    def started():
        if not smoke:
            watch_show_requests(window, base, state)
        if WINDOWS:
            state["tray"] = start_windows_tray(window, base, state)
        else:
            from gi.repository import GLib

            def create_tray():
                try:
                    start_linux_tray(window, base, state)
                except (ImportError, ValueError, RuntimeError) as error:
                    print(f"Linux tray unavailable: {error}", file=sys.stderr)
                return False

            GLib.idle_add(create_tray)
        if not smoke:
            return
        # WebKitGTK enforces the page's CSP against evaluate_js's eval wrapper.
        evaluate = window.evaluate_js if WINDOWS else window.run_js
        result = {"ok": False}
        for _ in range(100):
            try:
                result = {
                    "ok": evaluate("document.body.dataset.section || ''") in ("home", view),
                    "title": evaluate("document.title"),
                    "nav": evaluate("document.querySelectorAll('.nav-item').length"),
                    "agents": evaluate("document.querySelectorAll('#agents-chips .chip').length"),
                    "updates": evaluate("!!document.querySelector('#updates-installed')?.textContent"),
                    "doctor": evaluate("!!document.querySelector('#doctor-groups .doctor-row')"),
                    "schedule": evaluate("!!document.querySelector('#schedule-add:enabled')"),
                    "profiles": evaluate("!!document.querySelector('#profiles-enabled:enabled')"),
                    "backups": evaluate("!!document.querySelector('#backup-save:enabled')"),
                    "setup": evaluate("!!document.querySelector('#setup-list .setup-row')"),
                    "models": evaluate("!!document.querySelector('#models-source')"),
                    "model_picker": evaluate("typeof window.pywebview?.api?.choose_gguf === 'function'"),
                    "url_has_token": "token=" in (window.get_current_url() or ""),
                    "gui": window.gui.renderer,
                }
                view_ready = {"models": result["models"] and (result["model_picker"] or not WINDOWS),
                              "setup": result["setup"],
                              "updates": result["updates"], "doctor": result["doctor"], "backups": result["backups"],
                              "profiles": result["profiles"], "schedule": result["schedule"]}
                if result["ok"] and result["agents"] and view_ready.get(view, True):
                    break
            except Exception as error:  # page not ready yet
                result = {"ok": False, "error": str(error)}
            time.sleep(0.2)
        tray = state["tray"]
        time.sleep(1.5)
        result["tray"] = tray_visible()
        if not WINDOWS:
            result["tray_created"] = bool(tray)
        result["close_hides_to_tray"] = on_closing() is False  # what the window's close button does
        window.show()  # no screen capture here: it could record other windows on the desktop
        Path(smoke).write_text(json.dumps(result), encoding="utf-8")
        state["quitting"] = True
        if WINDOWS and tray:
            tray.stop()
        window.destroy()

    webview.start(started, gui=None if WINDOWS else "gtk")  # private mode: the session cookie is never stored on disk


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--view")
    parser.add_argument("--browser", action="store_true", help="open in the browser instead of a window")
    parser.add_argument("--smoke", help="open, check the page, write JSON and exit")
    args = parser.parse_args()
    if not args.smoke:
        detach_console()
    if not args.smoke and not args.browser and not acquire_single_instance():
        if not ask_running_instance(args.view):
            tell_already_running()
        return 0
    try:
        base = ensure_server()
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        message = f"AZ AI Center (new) could not start its local server:\n{error}"
        if WINDOWS:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)
        else:
            print(message, file=sys.stderr)
        return 1
    if not args.browser:
        try:
            import webview  # noqa: F401
        except ImportError:
            args.browser = True
    if args.browser:
        open_app_window(section_url(base, args.view) if args.view else base)
        return 0
    run_window(base, args.view, args.smoke)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
