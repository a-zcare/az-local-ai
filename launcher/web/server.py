#!/usr/bin/env python3
"""AZ AI Center web launcher server (standard library only).

Listens on 127.0.0.1 only. Every request except /api/health needs the random
token from ~/.config/az-agents/ui-token (mode 600): either the `az_ui` cookie,
set after opening `/?token=…` once, or `Authorization: Bearer …`. All actions go
through `az-agents …`; the server keeps no runner logic of its own.

    server.py serve [--port N]   run in the foreground
    server.py ensure             start in the background if needed, print JSON {url, port}
    server.py url                print the sign-in URL of the running server
    server.py status             print JSON about the running server
    server.py stop               stop the running server
"""
import argparse
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

HOST = "127.0.0.1"  # never configurable: the launcher is local-only
# Distinct cookie hosts under the same site, so Open WebUI's own SameSite
# session cookie is available to embedded chat attachments.
BROWSER_HOST = "launcher.az-ai.localhost"
MEDIA_HOST = "apps.az-ai.localhost"
ALLOWED_HOSTS = (HOST, "localhost", BROWSER_HOST)
DEFAULT_PORT = 8770
PORT_SPAN = 20
WEB = Path(__file__).resolve().parent
STATIC = WEB / "static"
CENTER_ROOT = WEB.parent.parent
sys.path.insert(0, str(CENTER_ROOT / "agents"))
import accounts
import parity
import profiles
import setup_wizard
import settings
import updates
import doctor

HOME = Path.home()
CONFIG = Path(os.getenv("XDG_CONFIG_HOME", HOME / ".config")) / "az-agents"
TOKEN_FILE = CONFIG / "ui-token"
SERVER_FILE = CONFIG / "ui-server.json"
UI_FILE = CONFIG / "ui.json"
ROLES_FILE = CONFIG / "roles.json"
SESSION_FILE = CONFIG / "session.json"
STATE_HOME = Path(os.getenv("XDG_STATE_HOME", HOME / ".local/state"))
LOG_FILE = STATE_HOME / "az-agents/ui-server.log"
VERSION = updates.runtime_version(CENTER_ROOT)
CHAT_WORKFLOW = CENTER_ROOT / "workflows/comfyui/api/fast.json"
MAX_BODY = 64 * 1024
STATUS_TTL = 3.0
RUNNER_READ = {"details", "stats", "catalog", "scenario-load"}
RUNNER_WRITE = {"start", "stop", "pause", "resume", "retry", "task-preview", "task-add",
                "plan-preview", "plan-confirm", "scenario-save", "queue-pause", "queue-resume",
                "queue-priority", "queue-move", "queue-dependencies", "handoff", "answer"}


def write_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(temp, path)


def task_library():
    current = settings.load_library(ROLES_FILE)
    seeded = settings.with_defaults(current)
    if seeded != current:
        write_private(ROLES_FILE, json.dumps(seeded, ensure_ascii=False, indent=2) + "\n")
    return seeded


def load_token(create=True):
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if TOKEN_FILE.stat().st_mode & 0o077:
            TOKEN_FILE.chmod(0o600)
        if len(token) >= 32:
            return token
    except FileNotFoundError:
        pass
    if not create:
        return None
    token = secrets.token_urlsafe(32)
    write_private(TOKEN_FILE, token + "\n")
    return token


def session_phase():
    try:
        return settings.read_json(SESSION_FILE).get("phase")
    except (OSError, ValueError):
        return "unknown"


def agent_cli(*args):
    command = os.getenv("AZ_UI_AGENTS") or str(CENTER_ROOT / "agents/az-agents.sh")
    return ["env", f"AZ_CENTER_ROOT={CENTER_ROOT}", "bash", command, *args]


def az_agents(*args, timeout=30, env=None, input_text=None):
    with subprocess.Popen(agent_cli(*args), env=os.environ | (env or {}),
                          stdin=subprocess.DEVNULL if input_text is None else subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                          text=True, errors="replace") as proc:
        try:
            out, err = proc.communicate(input=input_text, timeout=timeout)
            return proc.returncode, out, err
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            return 124, "", "Command timed out."


class StatusCache:
    def __init__(self):
        self.lock = threading.Lock()
        self.value = None
        self.stamp = 0.0

    def get(self):
        with self.lock:
            if self.value is None or time.monotonic() - self.stamp > STATUS_TTL:
                rc, out, err = az_agents("status", "--json")
                try:
                    self.value = json.loads(out) if rc == 0 else {"error": (err or out).strip()[-300:]}
                except ValueError:
                    self.value = {"error": "invalid status output"}
                self.stamp = time.monotonic()
            return self.value


class Handler(BaseHTTPRequestHandler):
    server_version = "AZ-AI-Center-Web"
    sys_version = ""

    def log_message(self, fmt, *args):  # no query strings (they may hold the token)
        sys.stderr.write(f"{self.log_date_time_string()} {self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")

    # ----- helpers -----
    def send(self, status, body=b"", ctype="application/json; charset=utf-8", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                         f"connect-src 'self'; frame-src http://{MEDIA_HOST}:3001 http://{MEDIA_HOST}:8190; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def host_ok(self):
        return self.headers.get("Host", "") in {f"{host}:{self.server.server_port}" for host in ALLOWED_HOSTS}

    def token_ok(self):
        token = self.server.token
        bearer = self.headers.get("Authorization", "")
        if bearer.startswith("Bearer ") and hmac.compare_digest(bearer[7:].strip(), token):
            return True
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:  # malformed cookie header
            return False
        return "az_ui" in cookie and hmac.compare_digest(cookie["az_ui"].value, token)

    def origin_ok(self):
        origin = self.headers.get("Origin")
        return origin is None or origin == "http://" + self.headers.get("Host", "")

    @staticmethod
    def parse(raw):
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("JSON object expected")
        return data

    def runner_command(self, action, data):
        runner = data.get("runner")
        home = next((home for home in parity.runner_homes() if str(home) == runner), None)
        if home is None:
            return HTTPStatus.BAD_REQUEST, {"error": "Select an available runner."}
        if action in ("task-preview", "task-add", "plan-preview"):
            folder = parity.field(data, "folder")
            data["folder"] = parity.desktop.project_path(folder)
        primary = Path(os.getenv("RUNNER_HOME", Path.home() / "az-runner")).expanduser().resolve()
        env = {"RUNNER_HOME": str(home), "AZ_RUNNER_PRIMARY": str(primary)}
        rc, out, err = az_agents("runner-window", action, env=env, input_text=json.dumps(data, ensure_ascii=False),
                                 timeout=650 if action == "plan-preview" and data.get("model") is True else 30)
        try:
            body = self.parse(out)
        except ValueError:
            return HTTPStatus.BAD_GATEWAY, {"error": err.strip()[-2000:] or "Invalid runner response."}
        return (HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST), body

    def launcher_command(self, section, action, data):
        if not settings.effective_ui(UI_FILE)["sections"][section]:
            return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
        try:
            if section == "accounts":
                target = data.get("target")
                if data.keys() != {"target"} or target not in ("claude", "codex", "all"):
                    raise ValueError
                rc, out, _ = az_agents("mcp", "install", "--target", target, timeout=60)
            elif action == "runners":
                return self.send(HTTPStatus.OK, {"runners": [
                    {"home": str(home), "name": home.name} for home in parity.runner_homes()]})
            else:
                rc, out, _ = az_agents(section, action, "--json",
                                       input_text=json.dumps(data, ensure_ascii=False))
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, self.parse(out))
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_REQUEST, {"error": "request"})

    def accounts_command(self, action, data=None):
        error = {"error": "Accounts operation failed."}
        try:
            rc, out, _ = az_agents("accounts", action, input_text=json.dumps(data) if data is not None else None)
            if rc == 0:
                return self.send(HTTPStatus.OK, self.parse(out))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return self.send(HTTPStatus.BAD_GATEWAY if action == "status" else HTTPStatus.BAD_REQUEST, error)

    def agents_command(self, action, data=None, *, preferences_only=False):
        cli_action = "status" if preferences_only and data is None else action
        try:
            rc, out, _ = az_agents("agents", cli_action, input_text=json.dumps(data) if data is not None else None)
            body = self.parse(out)
            if rc == 0 and preferences_only:
                body = {"safe_local": body["preferences"]["safe_local"]}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to read the agent registry."})
        return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, body)

    def models_command(self, action, data=None):
        if not settings.effective_ui(UI_FILE)["sections"]["models"]:
            return self.send(HTTPStatus.FORBIDDEN, {"error": "Models is disabled in Settings."})
        try:
            rc, out, _ = az_agents("models", action, input_text=json.dumps(data) if data is not None else None)
            body = self.parse(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to reach the models command."})
        if action in ("start", "default", "remove"):
            self.server.status.stamp = 0.0
        return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, body)

    def setup_command(self, *args):
        try:
            rc, out, _ = az_agents("setup", *args)
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, self.parse(out))
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to check the setup state."})

    def profiles_command(self, action, data=None):
        try:
            rc, out, _ = az_agents("profile", action, timeout=500,
                                   input_text=json.dumps(data) if data is not None else None)
            self.server.status.stamp = 0.0
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, self.parse(out))
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "storage"})

    def backup_command(self, action, data=None):
        try:
            rc, out, _ = az_agents("backup", action, timeout=86400 if action in {"run", "verify", "restore"} else 30,
                                   input_text=json.dumps(data) if data is not None else None)
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, self.parse(out))
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "command"})

    def doctor_command(self, *args, timeout=120):
        try:
            rc, out, _ = az_agents("doctor", *args, timeout=timeout)
            result = self.parse(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "command"})
        if rc == 0 and result.get("status") == "terminal":
            # Long or interactive repairs run in a visible terminal, never inside the server.
            try:
                parity.desktop.launch([agent_cli("doctor", "fix", result["fix"], "--confirmed", "--in-terminal")], str(HOME))
            except (OSError, RuntimeError, subprocess.SubprocessError):
                return self.send(HTTPStatus.BAD_GATEWAY, {"error": "terminal"})
            result = {"status": "opened", "fix": result["fix"]}
        return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, result)

    def update_command(self, action, *args):
        try:
            rc, out, _ = az_agents("update", action, *args, timeout=300 if action == "apply" else 120)
            result = self.parse(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "command"})
        try:
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_REQUEST, result)
        finally:
            if rc == 0 and result.get("restart_required"):
                # Deliver the result before stopping this instance. The next window
                # opens through current and uses the selected runtime.
                threading.Thread(target=self.server.shutdown, daemon=True).start()

    # ----- routing -----
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.host_ok():
            return self.send(HTTPStatus.MISDIRECTED_REQUEST, {"error": "bad host"})
        url = urlsplit(self.path)
        if url.path == "/api/health":
            return self.send(HTTPStatus.OK, {"ok": True, "app": "az-ai-center-web", "version": VERSION})
        query = parse_qs(url.query)
        if url.path == "/" and "token" in query:
            if not hmac.compare_digest(query["token"][0], self.server.token):
                return self.send(HTTPStatus.UNAUTHORIZED, self.denied_page(), "text/html; charset=utf-8")
            rest = urlencode({key: values[0] for key, values in query.items() if key != "token"})
            return self.send(HTTPStatus.SEE_OTHER, headers=(
                ("Location", "/" + (f"?{rest}" if rest else "")),
                ("Set-Cookie", f"az_ui={self.server.token}; Path=/; HttpOnly; SameSite=Strict")))
        if not self.token_ok():
            if url.path.startswith("/api/"):
                return self.send(HTTPStatus.UNAUTHORIZED, {"error": "token required"})
            return self.send(HTTPStatus.UNAUTHORIZED, self.denied_page(), "text/html; charset=utf-8")
        if url.path.startswith("/api/runner-window/"):
            action = url.path.removeprefix("/api/runner-window/")
            if action not in RUNNER_READ:
                return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            if not settings.effective_ui(UI_FILE)["sections"]["runner"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Runner is disabled in Settings."})
            data = {key: values[0] for key, values in query.items()}
            data["attempt"] = data.get("attempt") == "true"
            try:
                code, body = self.runner_command(action, data)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                code, body = HTTPStatus.BAD_GATEWAY, {"error": str(error)}
            return self.send(code, body)
        if url.path in ("/api/schedule/list", "/api/decisions/list", "/api/schedule/runners", "/api/decisions/runners"):
            _, _, section, action = url.path.split("/")
            return self.launcher_command(section, action, {"runner": query["runner"][0]} if "runner" in query else {})
        if url.path == "/api/settings/local-safety":
            return self.agents_command("status", preferences_only=True)
        if url.path == "/api/profiles":
            return self.profiles_command("list")
        if url.path in ("/api/backups/list", "/api/backups/status"):
            if not settings.effective_ui(UI_FILE)["sections"]["backups"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            return self.backup_command(url.path.rsplit("/", 1)[1])
        if url.path == "/api/doctor/check":
            if not settings.effective_ui(UI_FILE)["sections"]["doctor"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            return self.doctor_command("check")
        if url.path == "/api/updates/list":
            if not settings.effective_ui(UI_FILE)["sections"]["updates"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            return self.update_command("list")
        if url.path == "/api/setup/check":
            if not settings.effective_ui(UI_FILE)["sections"]["setup"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Setup is disabled in Settings."})
            return self.setup_command("check")
        if url.path in ("/api/models/list", "/api/models/job"):
            return self.models_command(url.path.rsplit("/", 1)[-1])
        if url.path == "/api/agents/status":
            if not settings.effective_ui(UI_FILE)["sections"]["agents"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Agents is disabled in Settings."})
            return self.agents_command("status")
        if url.path == "/api/accounts/status":
            if not settings.effective_ui(UI_FILE)["sections"]["accounts"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Accounts is disabled in Settings."})
            return self.accounts_command("status")
        if url.path == "/api/status":
            return self.send(HTTPStatus.OK, self.server.status.get())
        if url.path == "/api/ui":
            return self.send(HTTPStatus.OK, settings.load_ui(UI_FILE))
        if url.path == "/api/parity":
            return self.send(HTTPStatus.OK, parity.preferences(CONFIG))
        if url.path == "/api/settings/roles":
            try:
                with self.server.settings_lock:
                    library = task_library()
                return self.send(HTTPStatus.OK, library)
            except (OSError, ValueError):
                return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to read roles.json."})
        if url.path == "/api/settings/skills":
            rc, out, err = az_agents("skills", "status")
            try:
                if rc == 0:
                    return self.send(HTTPStatus.OK, {"skills": json.loads(out)["available"]})
            except (ValueError, KeyError):
                pass
            return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to read the Agent Kit catalog."})
        if url.path == "/api/session":
            return self.send(HTTPStatus.OK, {"phase": session_phase()})
        if url.path == "/api/chat/workflow":
            if not settings.effective_ui(UI_FILE)["sections"]["chat"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Chat is disabled in Settings."})
            return self.send(HTTPStatus.OK, CHAT_WORKFLOW.read_bytes(), headers=(
                ("Content-Disposition", 'attachment; filename="az-chat-fast.json"'),))
        if url.path.startswith("/api/"):
            return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        return self.static(url.path)

    def do_POST(self):
        self.mutate()

    def do_PUT(self):
        self.mutate()

    def mutate(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self.send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"},
                             headers=(("Connection", "close"),))
        raw = self.rfile.read(length)  # always drain the body so the reply is delivered
        if not self.host_ok():
            return self.send(HTTPStatus.MISDIRECTED_REQUEST, {"error": "bad host"})
        # The custom header forces a CORS preflight that this server never approves.
        if not self.token_ok() or not self.origin_ok() or self.headers.get("X-AZ-UI") != "1":
            return self.send(HTTPStatus.UNAUTHORIZED, {"error": "token required"})
        path = urlsplit(self.path).path
        try:
            data = self.parse(raw)
        except (ValueError, UnicodeDecodeError):
            return self.send(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON request."})
        ui = settings.effective_ui(UI_FILE)
        if path == "/api/settings/local-safety" and self.command == "PUT":
            if data.keys() != {"safe_local"} or type(data["safe_local"]) is not bool:
                return self.send(HTTPStatus.BAD_REQUEST, {"error": "Expected a local safety setting."})
            return self.agents_command("preferences", data, preferences_only=True)
        if self.command == "POST" and path in ("/api/updates/check", "/api/updates/apply", "/api/updates/rollback"):
            if not ui["sections"]["updates"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            action = path.rsplit("/", 1)[1]
            field = {"check": None, "apply": "tag", "rollback": "runtime"}[action]
            if field is None and not data:
                return self.update_command(action)
            value = data.get(field)
            if field is not None and set(data) == {field} and isinstance(value, str):
                pattern = updates.VERSION if field == "tag" else updates.RUNTIME_ID
                if pattern.fullmatch(value):
                    return self.update_command(action, value)
            return self.send(HTTPStatus.BAD_REQUEST, {"error": "request"})
        if (self.command == "POST" and path.startswith("/api/profiles/")
                and path.removeprefix("/api/profiles/") in profiles.REQUESTS):
            return self.profiles_command(path.removeprefix("/api/profiles/"), data)
        if self.command == "POST" and path in ("/api/schedule/add", "/api/schedule/remove",
                                                "/api/decisions/answer", "/api/accounts/mcp"):
            _, _, section, action = path.split("/")
            if path == "/api/schedule/add" and isinstance(data.get("folder"), str) and data["folder"].strip():
                try:
                    data["folder"] = parity.desktop.project_path(data["folder"])
                except (OSError, ValueError, subprocess.SubprocessError):
                    return self.send(HTTPStatus.BAD_REQUEST, {"error": "folder"})
            return self.launcher_command(section, action, data)
        if self.command == "POST" and path.startswith("/api/backups/"):
            if not ui["sections"]["backups"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            action = path.rsplit("/", 1)[1]
            if path == "/api/backups/run" and not data:
                return self.backup_command(action)
            if path == f"/api/backups/{action}" and action in ("configure", "verify", "restore", "prune"):
                return self.backup_command(action, data)
            return self.send(HTTPStatus.BAD_REQUEST, {"error": "request"})
        if self.command == "POST" and path in ("/api/doctor/fix", "/api/doctor/report", "/api/doctor/open-reports"):
            if not ui["sections"]["doctor"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "disabled"})
            if path == "/api/doctor/fix":
                fix, confirmed = data.get("fix"), data.get("confirmed")
                if (data.keys() != {"fix", "confirmed"} or type(confirmed) is not bool or not isinstance(fix, str)
                        or not doctor.FIX_ID.fullmatch(fix)):
                    return self.send(HTTPStatus.BAD_REQUEST, {"error": "request"})
                return self.doctor_command("fix", fix, *(["--confirmed"] if confirmed else []), timeout=150)
            if data:
                return self.send(HTTPStatus.BAD_REQUEST, {"error": "request"})
            if path == "/api/doctor/report":
                return self.doctor_command("report", timeout=180)
            folder = STATE_HOME / "az-agents/doctor-reports"
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                parity.desktop.open_folder(str(folder))
            except (OSError, RuntimeError, subprocess.SubprocessError):
                return self.send(HTTPStatus.BAD_GATEWAY, {"error": "open"})
            return self.send(HTTPStatus.OK, {"opened": True})
        if path in ("/api/setup/plan", "/api/setup/run") and self.command == "POST":
            if not ui["sections"]["setup"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Setup is disabled in Settings."})
            step, action = data.get("step"), data.get("action")
            if not isinstance(step, str) or step not in setup_wizard.SOURCES or action not in ("install", "connect", "update") or (action == "update" and step != "kit"):
                return self.send(HTTPStatus.BAD_REQUEST, {"error": "Invalid setup action."})
            if path == "/api/setup/plan":
                if data.keys() != {"step", "action"}:
                    return self.send(HTTPStatus.BAD_REQUEST, {"error": "Invalid setup plan request."})
                return self.setup_command(action, step)
            approval, admin = data.get("approval"), data.get("admin")
            if (data.keys() != {"step", "action", "approval", "admin"} or type(admin) is not bool
                    or admin != (step == "wsl") or not isinstance(approval, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", approval)):
                return self.send(HTTPStatus.BAD_REQUEST, {"error": "Confirm the setup plan first."})
            args = [action, step, "--confirm", approval]
            if admin:
                args.append("--admin-restart")
            try:
                parity.desktop.launch([agent_cli("setup", *args)], str(HOME))
            except (OSError, RuntimeError, subprocess.SubprocessError):
                return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to open a terminal."})
            return self.send(HTTPStatus.OK, {"opened": True})
        if path.startswith("/api/models/") and self.command == "POST":
            action = path.rsplit("/", 1)[-1]
            if action in ("preview", "start", "default", "remove") and path == f"/api/models/{action}":
                return self.models_command(action, data)
            return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if path.startswith("/api/agents/") and self.command == "POST":
            if not ui["sections"]["agents"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Agents is disabled in Settings."})
            action = path.removeprefix("/api/agents/")
            if action in ("preferences", "order", "save"):
                return self.agents_command(action, data)
            return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if path.startswith("/api/accounts/") and self.command == "POST":
            if not ui["sections"]["accounts"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Accounts is disabled in Settings."})
            action = path.removeprefix("/api/accounts/")
            if action in ("save-key", "remove-key"):
                return self.accounts_command(action, data)
            if action == "auth":
                provider, operation = data.get("provider"), data.get("operation")
                if not isinstance(provider, str) or provider not in accounts.AUTH or operation not in ("login", "logout"):
                    return self.send(HTTPStatus.BAD_REQUEST, {"error": "Invalid terminal action."})
                try:
                    parity.desktop.launch([agent_cli("accounts", "auth", provider, operation)], str(HOME))
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to open a terminal."})
                return self.send(HTTPStatus.OK, {"opened": True})
            return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if path.startswith("/api/runner-window/") and self.command == "POST":
            action = path.removeprefix("/api/runner-window/")
            if action not in RUNNER_WRITE:
                return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            if not ui["sections"]["runner"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Runner is disabled in Settings."})
            if action in ("pause", "resume") and not ui["features"]["runnerPause"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Runner pause is disabled in Settings."})
            # Previews and scenario edits can run without blocking Stop all.
            independent = action in ("task-preview", "plan-preview", "scenario-save")
            lock = self.server.runner_draft_lock if independent else self.server.session_lock
            if not lock.acquire(blocking=False):
                return self.send(HTTPStatus.CONFLICT, {"error": "A Runner or session action is in progress."})
            try:
                if not independent and session_phase() is not None:
                    return self.send(HTTPStatus.CONFLICT, {"error": "Restore the saved session first."})
                code, body = self.runner_command(action, data)
            except ValueError as error:
                code, body = HTTPStatus.BAD_REQUEST, {"error": str(error)}
            except (OSError, subprocess.SubprocessError) as error:
                code, body = HTTPStatus.BAD_GATEWAY, {"error": str(error)}
            finally:
                if not independent:
                    self.server.status.stamp = 0.0
                lock.release()
            return self.send(code, body)
        if path in ("/api/ui", "/api/settings/roles") and self.command == "PUT":
            try:
                with self.server.settings_lock:
                    if path == "/api/ui":
                        patch = settings.validate_ui(data)
                        folder = patch.get("defaults", {}).get("folder")
                        if folder:
                            patch["defaults"]["folder"] = parity.desktop.project_path(folder)
                        merged = settings.merge_ui(settings.load_ui(UI_FILE), patch)
                        target = UI_FILE
                    else:
                        current = task_library()
                        if current["revision"] != data.get("revision"):
                            return self.send(HTTPStatus.CONFLICT, {"error": "Settings changed. Reopen the section and retry."})
                        merged = settings.edit_library(current, data)
                        target = ROLES_FILE
                    write_private(target, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
            except ValueError as error:
                return self.send(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except OSError:
                return self.send(HTTPStatus.BAD_GATEWAY, {"error": "Unable to save settings."})
            return self.send(HTTPStatus.OK, merged)
        if path in ("/api/stop-all", "/api/resume-all") and self.command == "POST":
            if not ui["features"]["sessionControls"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Session controls are disabled in Settings."})
            lock = self.server.session_lock
            if not lock.acquire(blocking=False):
                return self.send(HTTPStatus.CONFLICT, {"error": "A session, runner or stack action is running."})
            try:
                result = az_agents(path.removeprefix("/api/"), timeout=360)
            finally:
                self.server.status.stamp = 0.0
                lock.release()
            code, body = parity.output(*result, phase=session_phase())
            return self.send(code, body)
        if path in ("/api/runner/pause", "/api/runner/resume") and self.command == "POST":
            if not ui["features"]["runnerPause"]:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "Runner pause is disabled in Settings."})
            lock = self.server.session_lock
            if not lock.acquire(blocking=False):
                return self.send(HTTPStatus.CONFLICT, {"error": "A session, runner or stack action is running."})
            try:
                if session_phase() is not None:
                    return self.send(HTTPStatus.CONFLICT, {"error": "Restore the saved session first."})
                rc, out, err = az_agents("runner", path.rsplit("/", 1)[1])
            finally:
                self.server.status.stamp = 0.0
                lock.release()
            return self.send(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_GATEWAY,
                             {"ok": rc == 0, "output": (out + err).strip()[-2000:]})
        if path.startswith("/api/parity/") and self.command == "POST":
            group = path.removeprefix("/api/parity/")
            action = data.get("action")
            section = {"agent": "agents", "runner": "runner", "skills": "skills", "accounts": "accounts"}.get(group)
            stack_sections = {"only-chat": "chat", "images-async": "images", "images-stop": "images",
                              "status": "home", "logs": "home"}
            if group == "stack":
                section = stack_sections.get(action, "services") if isinstance(action, str) else "services"
                if ui["sections"]["services"]:
                    section = "services"
            settings_access = group == "agent" and action == "setting" and data.get("key") == "AGENT_ORDER"
            if section and not ui["sections"][section] and not settings_access:
                return self.send(HTTPStatus.FORBIDDEN, {"error": "This section is disabled in Settings."})
            lock = self.server.action_locks.get(group)
            if lock is None:
                return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
            if not lock.acquire(blocking=False):
                return self.send(HTTPStatus.CONFLICT, {"error": "An action in this section is already running."})
            try:
                if group in ("stack", "runner") and session_phase() is not None and action not in (
                        "status", "logs", "details", "open-logs", "open-pending"):
                    code, body = HTTPStatus.CONFLICT, {"error": "Restore the saved session first."}
                else:
                    code, body = parity.dispatch(group, data, az_agents, agent_cli, CONFIG, write_private, LOG_FILE)
            except ValueError as error:
                code, body = HTTPStatus.BAD_REQUEST, {"error": str(error)}
            except subprocess.CalledProcessError as error:
                code, body = HTTPStatus.BAD_GATEWAY, {"error": str(error.stderr or "Desktop action failed.")[-2000:]}
            except subprocess.TimeoutExpired:
                code, body = HTTPStatus.GATEWAY_TIMEOUT, {"error": "Action timed out."}
            except (OSError, RuntimeError) as error:
                code, body = HTTPStatus.BAD_GATEWAY, {"error": str(error)}
            finally:
                self.server.status.stamp = 0.0
                lock.release()
            return self.send(code, body)
        return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def static(self, path):
        if path in ("/", ""):
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if not target.is_relative_to(STATIC) or not target.is_file():
            return self.send(HTTPStatus.NOT_FOUND, {"error": "not found"})
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        return self.send(HTTPStatus.OK, target.read_bytes(), ctype)

    @staticmethod
    def denied_page():
        return ("<!doctype html><meta charset=utf-8><title>AZ AI Center</title>"
                "<p>Access token required. Open <b>AZ AI Center (new)</b> or run "
                "<code>az-agents ui url</code> in WSL/Linux and open the printed link.</p>")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True  # Linux: only skips TIME_WAIT, two listeners on one port stay impossible

    def __init__(self, port, token):
        super().__init__((HOST, port), Handler)
        self.token = token
        self.status = StatusCache()
        self.settings_lock = threading.Lock()
        self.session_lock = threading.Lock()
        self.runner_draft_lock = threading.Lock()
        self.action_locks = {group: threading.Lock() for group in ("agent", "skills", "accounts", "desktop")}
        self.action_locks.update(stack=self.session_lock, runner=self.session_lock)


def bind(port=None):
    token = load_token()
    candidates = [port] if port is not None else range(DEFAULT_PORT, DEFAULT_PORT + PORT_SPAN)
    error = None
    for candidate in candidates:
        try:
            return Server(candidate, token)
        except OSError as exc:
            error = exc
    raise SystemExit(f"No free port on {HOST}: {error}")


def read_server():
    try:
        info = json.loads(SERVER_FILE.read_text(encoding="utf-8"))
        return info if isinstance(info, dict) else None
    except (OSError, ValueError):
        return None


def healthy(port):
    try:
        with build_opener(ProxyHandler({})).open(f"http://{HOST}:{port}/api/health", timeout=2) as reply:
            return json.load(reply).get("app") == "az-ai-center-web"
    except (OSError, ValueError):
        return False


def running():
    info = read_server()
    if info and isinstance(info.get("port"), int) and healthy(info["port"]):
        return info
    return None


def sign_in_url(port, view=None):
    query = {"token": load_token()}
    if view:
        query["view"] = view
    return f"http://{BROWSER_HOST}:{port}/?{urlencode(query)}"


def backup_scheduler(stop):
    while not stop.is_set():
        try:
            az_agents("backup", "tick", timeout=86400)
        except (OSError, subprocess.SubprocessError):
            pass  # the next tick will try again if the current slot was never recorded
        stop.wait(30)


def serve(port):
    httpd = bind(port)
    actual = httpd.server_address[1]
    write_private(SERVER_FILE, json.dumps({"pid": os.getpid(), "port": actual, "version": VERSION}) + "\n")
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=httpd.shutdown, daemon=True).start())
    print(f"AZ AI Center web launcher on http://{HOST}:{actual}/ (token in {TOKEN_FILE})", flush=True)
    stop = threading.Event()
    threading.Thread(target=backup_scheduler, args=(stop,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        info = read_server()
        if info and info.get("pid") == os.getpid():
            SERVER_FILE.unlink(missing_ok=True)
    return 0


def ensure(view=None):
    info = running()
    if not info:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(LOG_FILE, "ab", buffering=0) as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"], stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log, start_new_session=True, close_fds=True)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not (info := running()):
            time.sleep(0.2)
    if not info:
        print(json.dumps({"error": f"server did not start, see {LOG_FILE}"}))
        return 1
    print(json.dumps({"url": sign_in_url(info["port"], view), "port": info["port"]}))
    return 0


def stop():
    info = read_server()
    if not info or not running():
        print("not running")
        return 0
    try:
        cmdline = Path(f"/proc/{info['pid']}/cmdline").read_bytes()
    except OSError:
        cmdline = b""
    if b"server.py" not in cmdline:
        print("not running")
        return 0
    os.kill(info["pid"], signal.SIGTERM)
    for _ in range(50):
        if not running():
            break
        time.sleep(0.1)
    print("stopped")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", default="serve", choices=("serve", "ensure", "url", "status", "stop", "startup"))
    parser.add_argument("startup_action", nargs="?", choices=("status", "on", "off"))
    parser.add_argument("--port", type=int)
    parser.add_argument("--view", choices=settings.SECTIONS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    if args.action == "startup":
        result = parity.desktop.startup(args.startup_action or "status")
        print(json.dumps({"startup": result}))
        return int(result == "startupUnavailable")
    if args.startup_action:
        parser.error("startup_action is only valid with startup")
    if args.action == "serve":
        return serve(args.port)
    if args.action == "ensure":
        return ensure(args.view)
    if args.action == "stop":
        return stop()
    info = running()
    if args.action == "status":
        print(json.dumps({"running": bool(info), **({"port": info["port"], "pid": info["pid"]} if info else {})}))
        return 0
    if not info:
        print("not running; start with: az-agents ui ensure", file=sys.stderr)
        return 1
    print(sign_in_url(info["port"], args.view))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
