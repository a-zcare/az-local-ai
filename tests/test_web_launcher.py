"""API tests for the web launcher (launcher/web/server.py) and its JSON status sources."""
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "launcher/web/server.py"
STATIC = ROOT / "launcher/web/static"
sys.path.insert(0, str(ROOT / "agents"))
import backups
import executors
import profiles
import updates


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = build_opener(ProxyHandler({}), NoRedirect)


class WebLauncherApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        base = Path(cls.temp.name)
        cls.config = base / "config"
        cls.runners = [base / "runner-a", base / "runner-b"]
        for home in cls.runners:
            for folder in ("pending", "done", "failed", "state", "logs"):
                (home / folder).mkdir(parents=True)
        (cls.runners[0] / "pending/task-one.md").write_text("REPO=/tmp\n\nx\n")
        (cls.runners[0] / "done/task-zero.md").write_text("REPO=/tmp\n\nx\n")
        until = int(time.time()) + 3600
        (cls.runners[0] / "state/claude.blocked").write_text(str(until))
        (cls.runners[0] / "state/claude.reason").write_text("quota")
        (cls.runners[0] / "state/codex.available").write_text(str(int(time.time())))
        cls.env = dict(os.environ, HOME=str(base), XDG_CONFIG_HOME=str(cls.config),
                       XDG_DATA_HOME=str(base / "data"), XDG_STATE_HOME=str(base / "state"), RUNNER_HOME=str(cls.runners[0]),
                       RUNNER_HOMES=":".join(map(str, cls.runners)), LOCAL_AI="off")
        models = ["llm-fixture", "embedding-fixture"]

        class OllamaFixture(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def response(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                self.response({"models": [{"name": name} for name in models]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate" and body["keep_alive"] == 0:
                    models.remove(body["model"])
                self.response({})

        cls.models = models
        model_server = ThreadingHTTPServer(("127.0.0.1", 0), OllamaFixture)
        thread = threading.Thread(target=model_server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(model_server.server_close)
        cls.addClassCleanup(model_server.shutdown)
        cls.env.update(AZ_STACK_DIR=str(base / "fixture-stack"), AZ_OLLAMA_PORT=str(model_server.server_port))
        cls.stack = Path(cls.env["AZ_STACK_DIR"])
        cls.stack.mkdir()
        (cls.stack / "compose.yaml").touch()
        bins = base / ".local/bin"
        bins.mkdir(parents=True)
        docker = bins / "docker"
        docker.write_text(
            '#!/usr/bin/env bash\n'
            'case "$*" in\n'
            '  "info"|"compose version"|"--host unix:///var/run/docker.sock info"|"--host unix:///var/run/docker.sock compose version") exit 0 ;;\n'
            '  "--host unix:///var/run/docker.sock compose up -d --no-deps --no-recreate --no-build --pull never "*) echo "$*" >> profile-actions.log ;;\n'
            '  "compose ps --status running --services") printf "open-webui\\nqdrant\\n" ;;\n'
            '  "compose stop -t 20") [[ ! -f fail-stop ]] && echo "$*" >> actions.log ;;\n'
            '  "compose start open-webui qdrant") echo "$*" >> actions.log ;;\n'
            '  *) exit 2 ;;\n'
            'esac\n')
        docker.chmod(0o700)
        # No native listener from the surrounding host belongs to this fixture.
        ss = bins / "ss"
        ss.write_text("#!/usr/bin/env bash\nexit 0\n")
        ss.chmod(0o700)
        systemctl = bins / "systemctl"
        systemctl.write_text("#!/usr/bin/env bash\nexit 1\n")
        systemctl.chmod(0o700)
        for name, command in {
            "claude": r"""case "$*" in
  "auth status") printf '%s\n' '{"loggedIn":true,"email":"fixture@example.invalid"}' ;;
  "auth login") touch terminal-login ;;
  "auth logout") touch terminal-logout ;;
  *) exit 2 ;;
esac""",
            "codex": """printf '%s\n' 'Not logged in' >&2; exit 1""",
            "gh": """printf '%s\n' '✓ Logged in to github.com account fixture' "- Active account: true" "- Token scopes: 'repo', 'read:org'" >&2""",
        }.items():
            cli = bins / name
            cli.write_text("#!/bin/sh\n" + command + "\n")
            cli.chmod(0o700)
        cls.env["PATH"] = str(bins) + os.pathsep + cls.env["PATH"]
        terminal = bins / "x-terminal-emulator"
        terminal.write_text('#!/bin/sh\ntest "$1" = "-e" || exit 2\nshift\nexec "$@"\n')
        terminal.chmod(0o700)
        for key in ("AZ_UI_AGENTS", "TMUX", "TMUX_PANE", "WSL_DISTRO_NAME"):
            cls.env.pop(key, None)
        # The fixture x-terminal-emulator above is the only terminal this server can open, so
        # launches stay enabled even when the suite itself runs under AZ_NO_DESKTOP_LAUNCH=1.
        cls.env["AZ_NO_DESKTOP_LAUNCH"] = ""
        cls.proc = subprocess.Popen([sys.executable, SERVER, "serve", "--port", "0"], env=cls.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        info_file = cls.config / "az-agents/ui-server.json"
        for _ in range(100):
            if info_file.is_file():
                break
            time.sleep(0.1)
        cls.port = json.loads(info_file.read_text())["port"]
        cls.token = (cls.config / "az-agents/ui-token").read_text().strip()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.communicate(timeout=10)
        cls.temp.cleanup()

    def call(self, path, method="GET", body=None, headers=None, auth="bearer"):
        headers = dict(headers or {})
        if auth == "bearer":
            headers["Authorization"] = f"Bearer {self.token}"
        elif auth == "cookie":
            headers["Cookie"] = f"az_ui={self.token}"
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers.setdefault("Content-Type", "application/json")
        request = Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with OPENER.open(request, timeout=30) as reply:
                return reply.status, dict(reply.headers), reply.read()
        except HTTPError as error:
            with error:
                return error.code, dict(error.headers), error.read()

    def test_token_file_is_private_and_random(self):
        path = self.config / "az-agents/ui-token"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertGreaterEqual(len(self.token), 40)

    def test_listens_only_on_loopback(self):
        out = subprocess.run(["ss", "-ltnH", f"sport = :{self.port}"], capture_output=True, text=True).stdout
        addresses = {line.split()[3] for line in out.splitlines() if line.strip()}
        self.assertEqual(addresses, {f"127.0.0.1:{self.port}"})
        self.assertNotIn("--host", SERVER.read_text())

    def test_token_required_everywhere_except_health(self):
        for path in ("/", "/index.html", "/app.js", "/i18n/en.json", "/api/status", "/api/ui"):
            with self.subTest(path=path):
                self.assertEqual(self.call(path, auth=None)[0], 401)
                self.assertEqual(self.call(path, auth=None, headers={"Cookie": "az_ui=wrong"})[0], 401)
                self.assertEqual(self.call(path, auth=None, headers={"Authorization": "Bearer wrong"})[0], 401)
        status, _, body = self.call("/api/health", auth=None)
        self.assertEqual(status, 200)
        self.assertEqual(set(json.loads(body)), {"ok", "app", "version"})

    def test_sign_in_link_sets_strict_cookie_and_hides_token(self):
        status, headers, _ = self.call(f"/?token={self.token}&view=runner", auth=None)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/?view=runner")
        cookie = headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, cookie)
        self.assertEqual(self.call("/?token=wrong", auth=None)[0], 401)
        self.assertEqual(self.call("/", auth="cookie")[0], 200)

    def test_rejects_foreign_host_header(self):
        status, _, _ = self.call("/api/status", headers={"Host": f"attacker.example:{self.port}"})
        self.assertEqual(status, 421)

    def test_security_headers(self):
        _, headers, _ = self.call("/")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_static_cannot_escape_root(self):
        for path in ("/../server.py", "/%2e%2e/server.py", "/i18n/../../server.py"):
            with self.subTest(path=path):
                self.assertEqual(self.call(path)[0], 404)

    def test_status_reports_real_runner_data(self):
        status, _, body = self.call("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual([s["port"] for s in data["services"]], [11434, 3001, 8190, 4000, 8010, 6333, 5678, 8888])
        agents = {agent["id"]: agent for agent in data["agents"]}
        self.assertEqual(agents["claude"]["state"], "quota")
        self.assertTrue(agents["claude"]["retry_at"])
        self.assertEqual(agents["codex"]["state"], "ok")
        self.assertEqual(agents["qwen"]["state"], "off")
        self.assertEqual([r["name"] for r in data["runners"]], ["runner-a", "runner-b"])
        self.assertEqual(data["runners"][0]["counts"], {"pending": 1, "done": 1, "failed": 0})
        self.assertEqual(data["profile"], {"enabled": False, "active": None, "revision": 0})

    def test_profiles_apply_without_stopping_runner_or_services(self):
        route = "/api/profiles"
        headers = {"X-AZ-UI": "1"}
        profile_path = self.config / "az-agents/profiles.json"
        actions = self.stack / "profile-actions.log"
        self.addCleanup(profile_path.unlink, missing_ok=True)
        self.addCleanup(actions.unlink, missing_ok=True)
        self.assertEqual(self.call(route, auth=None)[0], 401)
        self.assertEqual(self.call(route + "/enable", "POST", {"enabled": True}, auth="cookie")[0], 401)
        self.assertFalse(json.loads(self.call(route)[2])["enabled"])
        self.assertFalse(profile_path.exists())
        self.assertEqual(self.call(route + "/switch", "POST", {"id": "cloud"}, headers)[0], 400)
        self.assertEqual(self.call(route + "/enable", "POST", {"enabled": True}, headers)[0], 200)
        self.assertEqual(self.call("/api/models/list")[0], 403)
        self.assertEqual(self.call("/api/runner-window/catalog?" + urlencode({"runner": self.runners[0]}))[0], 200)
        self.assertEqual(stat.S_IMODE(profile_path.stat().st_mode), 0o600)
        queue = self.runners[0]
        pending = queue / "pending/task-one.md"
        original = pending.read_bytes()
        with (queue / "state/lock").open("a") as runner:
            fcntl.flock(runner, fcntl.LOCK_EX)
            code, _, body = self.call(route + "/switch", "POST", {"id": "work"}, headers)
            self.assertEqual(code, 200, body)
            self.assertEqual(json.loads(body)["launch"]["services"], {"qdrant": "started", "searxng": "started"})
            self.assertTrue(profiles.runner_active(queue))
            self.assertFalse((queue / "state/paused").exists())
            self.assertEqual(pending.read_bytes(), original)
        self.assertEqual([line.split()[-1] for line in actions.read_text().splitlines()], ["qdrant", "searxng"])
        self.assertIsNone(json.loads(self.call("/api/session")[2])["phase"])
        self.assertEqual(self.call(route + "/enable", "POST", {"enabled": False}, headers)[0], 200)
        self.assertEqual(self.call("/api/models/job")[0], 200)

    def test_ui_settings_validated_and_private(self):
        self.assertEqual(self.call("/api/ui", "PUT", {"lang": "ru"})[0], 401, "custom header required")
        cross = {"X-AZ-UI": "1", "Origin": "http://evil.example"}
        self.assertEqual(self.call("/api/ui", "PUT", {"lang": "ru"}, cross)[0], 401)
        self.assertEqual(self.call("/api/ui", "PUT", {"lang": "ru"}, {"X-AZ-UI": "1"}, auth=None)[0], 401)
        for bad in ({"lang": "de"}, {"theme": "pink"}, {"scale": 5}, {"scale": True}, {"other": 1}):
            with self.subTest(bad=bad):
                self.assertEqual(self.call("/api/ui", "PUT", bad, {"X-AZ-UI": "1"})[0], 400)
        good = {"lang": "ru", "theme": "light", "scale": 1.5}
        origin = {"X-AZ-UI": "1", "Origin": self.base}
        status, _, body = self.call("/api/ui", "PUT", good, origin, auth="cookie")
        self.assertEqual(status, 200)
        self.assertLessEqual(good.items(), json.loads(body).items())
        path = self.config / "az-agents/ui.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertLessEqual(good.items(), json.loads(self.call("/api/ui")[2]).items())
        sections = json.loads(self.call("/api/ui", "PUT", {"sections": {"chat": False, "home": False}},
                                        {"X-AZ-UI": "1"})[2])["sections"]
        self.assertFalse(sections["chat"])
        self.assertTrue(sections["home"] and sections["settings"] and sections["runner"])
        self.assertEqual(json.loads(self.call("/api/ui")[2])["sections"], sections)
        self.call("/api/ui", "PUT", {"lang": "en", "theme": "dark", "scale": 1, "sections": {"chat": True}},
                  {"X-AZ-UI": "1"})

        header = {"X-AZ-UI": "1"}
        self.assertEqual(self.call("/api/ui", "PUT", {"features": {"runnerPause": False}}, header)[0], 200)
        self.assertEqual(self.call("/api/runner/pause", "POST", {}, header)[0], 403)
        self.assertEqual(self.call("/api/ui", "PUT", {"features": {"runnerPause": True}}, header)[0], 200)
        self.assertEqual(self.call("/api/ui", "PUT", {"defaults": {"folder": "relative"}}, header)[0], 400)
        library = "/api/settings/roles"
        patch = {"collection": "formats", "id": "fixture", "revision": 0,
                 "values": {"name": "Checklist", "instructions": "Use checkboxes."}}
        self.assertEqual(self.call(library, auth=None)[0], 401)
        self.assertEqual(self.call(library, "PUT", patch, header)[0], 200)
        self.assertEqual(self.call(library, "PUT", patch, header)[0], 409)
        invalid = {"collection": "roles", "id": "role", "revision": 1,
                   "values": {"name": "Reviewer", "description": "", "rules": "", "format": "unknown", "skills": []}}
        self.assertEqual(self.call(library, "PUT", invalid, header)[0], 400)
        self.assertEqual(stat.S_IMODE((path.parent / "roles.json").stat().st_mode), 0o600)

    def test_setup_actions_require_token_and_explicit_confirmation(self):
        path = "/api/setup/"
        headers = {"X-AZ-UI": "1"}
        body = {"step": "wsl", "action": "install"}
        self.assertEqual(self.call(path + "check", auth=None)[0], 401)
        self.assertEqual(self.call(path + "run", "POST", body, headers, auth=None)[0], 401)
        self.assertEqual(self.call(path + "run", "POST", body, headers)[0], 400)
        self.assertEqual(self.call(path + "run", "POST", dict(body, approval="a" * 64, admin=False), headers)[0], 400)
        self.assertEqual(self.call(path + "plan", "POST", dict(body, step="custom-command"), headers)[0], 400)
        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"setup": False}}, headers)[0], 200)
        try:
            self.assertEqual(self.call(path + "check")[0], 403)
            self.assertEqual(self.call(path + "plan", "POST", body, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"setup": True}}, headers)

    def test_updates_require_explicit_authenticated_post(self):
        route = "/api/updates/"
        headers = {"X-AZ-UI": "1"}
        self.assertEqual(self.call(route + "list", auth=None)[0], 401)
        self.assertEqual(json.loads(self.call(route + "list")[2])["status"], "no-runtime")
        self.assertEqual(self.call(route + "check")[0], 404)
        self.assertEqual(self.call(route + "check", "POST", {})[0], 401)
        self.assertEqual(self.call(route + "apply", "POST", {"tag": "local/path"}, headers)[0], 400)
        self.assertEqual(self.call(route + "rollback", "POST", {"runtime": "/tmp/"}, headers)[0], 400)
        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"updates": False}}, headers)[0], 200)
        try:
            self.assertEqual(self.call(route + "list")[0], 403)
            self.assertEqual(self.call(route + "check", "POST", {}, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"updates": True}}, headers)

    def test_backup_routes_require_auth_and_explicit_enablement(self):
        route = "/api/backups/"
        headers = {"X-AZ-UI": "1"}
        self.assertEqual(self.call(route + "list", auth=None)[0], 401)
        code, _, body = self.call(route + "list")
        self.assertEqual(code, 200)
        initial = json.loads(body)
        self.assertFalse(initial["settings"]["enabled"])
        self.assertFalse(initial["settings"]["secrets"])
        self.assertEqual(initial["snapshots"], [])
        self.assertEqual(self.call(route + "run", "POST", {})[0], 401)
        code, _, body = self.call(route + "run", "POST", {}, headers)
        self.assertEqual((code, json.loads(body)["error"]), (400, "disabled"))
        self.assertEqual(self.call(route + "tick", "POST", {}, headers)[0], 400)
        settings = dict(initial["settings"], secrets=True)
        code, _, body = self.call(route + "configure", "POST", settings, headers)
        self.assertEqual((code, json.loads(body)["error"]), (400, "consent"))
        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"backups": False}}, headers)[0], 200)
        try:
            self.assertEqual(self.call(route + "list")[0], 403)
            self.assertEqual(self.call(route + "run", "POST", {}, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"backups": True}}, headers)

    def test_doctor_routes_validate_requests_and_settings(self):
        route = "/api/doctor/"
        headers = {"X-AZ-UI": "1"}
        self.assertEqual(self.call(route + "check", auth=None)[0], 401)
        code, _, body = self.call(route + "check")
        self.assertEqual(code, 200)
        result = json.loads(body)
        self.assertTrue(result["findings"] and set(result["counts"]) == {"problem", "warning", "info", "ok"})
        self.assertEqual({row["check"] for row in result["findings"]} - set(result["groups"]), set())
        self.assertEqual(self.call(route + "fix", "POST", {"fix": "chmod-settings", "confirmed": False})[0], 401)
        for bad in ({"fix": "rm -rf /", "confirmed": True}, {"fix": "chmod-settings"},
                    {"fix": "chmod-settings", "confirmed": "yes"}, {"fix": "chmod-settings", "confirmed": True, "x": 1}):
            self.assertEqual(self.call(route + "fix", "POST", bad, headers)[0], 400)
        secrets_file = self.config / "az-agents/secrets.env"
        existed = secrets_file.exists()
        if not existed:
            secrets_file.write_text("")
        mode = stat.S_IMODE(secrets_file.stat().st_mode)
        secrets_file.chmod(0o644)
        try:
            for expected in ("fixed", "already-ok"):
                code, _, body = self.call(route + "fix", "POST", {"fix": "chmod-settings", "confirmed": False}, headers)
                self.assertEqual((code, json.loads(body)["status"]), (200, expected))
                self.assertEqual(stat.S_IMODE(secrets_file.stat().st_mode), 0o600)
            code, _, body = self.call(route + "fix", "POST", {"fix": "start-runner:nowhere", "confirmed": False}, headers)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["status"], "already-ok")
        finally:
            secrets_file.chmod(mode)
            if not existed:
                secrets_file.unlink()
        self.assertEqual(self.call(route + "report", "POST", {"x": 1}, headers)[0], 400)
        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"doctor": False}}, headers)[0], 200)
        try:
            self.assertEqual(self.call(route + "check")[0], 403)
            self.assertEqual(self.call(route + "report", "POST", {}, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"doctor": True}}, headers)

    def test_models_routes_respect_interface_settings(self):
        route = "/api/models/"
        headers = {"X-AZ-UI": "1"}
        self.assertEqual(self.call(route + "job", auth=None)[0], 401)
        self.assertEqual(json.loads(self.call(route + "job")[2]), {"job": None})
        status, _, _ = self.call("/api/ui", "PUT", {"sections": {"models": False}}, headers)
        self.assertEqual(status, 200)
        try:
            for action in ("list", "job"):
                self.assertEqual(self.call(route + action)[0], 403)
            for action in ("preview", "start", "default", "remove"):
                self.assertEqual(self.call(route + action, "POST", {}, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"models": True}}, headers)

    def test_accounts_status_and_private_key_lifecycle(self):
        path = "/api/accounts/"
        headers = {"X-AZ-UI": "1"}
        code, _, body = self.call(path + "status", auth=None)
        self.assertEqual(code, 401)
        code, _, body = self.call(path + "status")
        self.assertEqual(code, 200)
        self.assertNotIn(b"fixture@example.invalid", body)
        rows = {row["id"]: row for row in json.loads(body)["accounts"]}
        self.assertEqual(rows["claude"]["state"], "signed-in")
        self.assertEqual(rows["codex"]["state"], "signed-out")
        self.assertEqual(rows["github"]["scopes"], ["repo", "read:org"])
        self.assertEqual(rows["ollama"]["state"], "ready")
        self.assertIn("llm-fixture", rows["ollama"]["models"])

        key = secrets.token_urlsafe(32)
        payload = {"provider": "deepseek", "key": key}
        stored = Path(self.env["HOME"]) / ".config/az-agents/secrets.env"
        self.assertEqual(self.call(path + "save-key", "POST", payload)[0], 401)
        self.assertEqual(self.call(path + "save-key", "POST", payload,
                                   {**headers, "Origin": "https://foreign.invalid"})[0], 401)
        self.assertFalse(stored.exists())
        self.assertEqual(self.call(path + "auth", "POST", {"provider": "bash", "operation": "login"}, headers)[0], 400)
        for operation in ("login", "logout"):
            request = {"provider": "claude", "operation": operation}
            self.assertEqual(self.call(path + "auth", "POST", request, headers)[0], 200)
            marker = stored.parents[2] / f"terminal-{operation}"
            for _ in range(60):
                if marker.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(marker.exists())
        self.assertEqual(self.call(path + "save-key", "POST", {**payload, "key": key + "\n"}, headers)[0], 400)
        code, _, body = self.call(path + "save-key", "POST", payload, headers)
        self.assertEqual(code, 200)
        self.assertTrue(key.encode() not in body and key in stored.read_text())
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)
        status = self.call(path + "status")[2]
        self.assertTrue(key.encode() not in status)
        provider, = json.loads(status)["providers"]
        self.assertFalse(provider["enabled"])
        self.assertEqual(provider["mask"], "••••••••")
        self.assertRegex(provider["modified"], r"^\d{4}-\d{2}-\d{2}T")

        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"accounts": False}}, headers)[0], 200)
        try:
            self.assertEqual(self.call(path + "status")[0], 403)
            self.assertEqual(self.call(path + "remove-key", "POST", {"provider": "deepseek"}, headers)[0], 403)
        finally:
            self.call("/api/ui", "PUT", {"sections": {"accounts": True}}, headers)
        self.assertEqual(self.call(path + "remove-key", "POST", {"provider": "deepseek"}, headers)[0], 200)
        self.assertTrue(key not in stored.read_text())
        log_path = Path(self.env["XDG_STATE_HOME"]) / "az-agents/ui-server.log"
        if log_path.exists():
            self.assertTrue(key not in log_path.read_text())

    def test_agents_registry_and_settings_visibility(self):
        header = {"X-AZ-UI": "1"}
        path = "/api/agents/"
        stored = self.config / "az-agents/agents.json"
        self.addCleanup(stored.unlink, missing_ok=True)
        self.assertEqual(self.call(path + "status", auth=None)[0], 401)
        data = json.loads(self.call(path + "status")[2])
        self.assertFalse(data["preferences"]["safe_local"])
        self.assertFalse(data["preferences"]["allow_critical_paid"])
        self.assertEqual(self.call(path + "save", "POST", {"id": "deepseek", "values": {
            "model": "fixture", "enabled": True}}, header)[0], 400)
        code, _, body = self.call(path + "order", "POST", {"order": ["codex", "claude"]}, header)
        self.assertEqual(code, 200, body)
        self.assertEqual([agent["id"] for agent in json.loads(body)["agents"]][:2], ["codex", "claude"])
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)
        self.assertEqual(self.call("/api/ui", "PUT", {"sections": {"agents": False}}, header)[0], 200)
        try:
            self.assertEqual(self.call(path + "status")[0], 403)
            self.assertEqual(self.call(path + "order", "POST", {"order": ["claude"]}, header)[0], 403)
            code, _, body = self.call("/api/settings/local-safety", "PUT", {"safe_local": True}, header)
            self.assertEqual(code, 200, body)
            self.assertEqual(json.loads(body), {"safe_local": True})
        finally:
            self.call("/api/ui", "PUT", {"sections": {"agents": True}}, header)

    def test_body_size_limit(self):
        status, _, _ = self.call("/api/ui", "PUT", {"lang": "x" * 70000}, {"X-AZ-UI": "1"})
        self.assertEqual(status, 413)

    def test_pause_and_resume_every_runner_home(self):
        status, _, body = self.call("/api/runner/pause", "POST", {}, {"X-AZ-UI": "1"})
        self.assertEqual(status, 200, body)
        self.assertTrue(all((home / "state/paused").exists() for home in self.runners))
        runners = json.loads(self.call("/api/status")[2])["runners"]
        self.assertTrue(all(runner["paused"] for runner in runners))
        status, _, _ = self.call("/api/runner/resume", "POST", {}, {"X-AZ-UI": "1"})
        self.assertEqual(status, 200)
        self.assertFalse(any((home / "state/paused").exists() for home in self.runners))

    def test_stop_and_resume_preserves_the_copied_queue(self):
        header = {"X-AZ-UI": "1"}
        runner = ROOT / "agents/runner.py"
        repo = Path(self.temp.name) / "work"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "-q", "--allow-empty", "-m", "fixture"],
                       check=True)
        pending = self.runners[0] / "pending/session-fixture.md"
        script = repo / "fixture.sh"
        script.write_text('#!/bin/sh\necho marker; while [ ! -f allow ]; do sleep 0.1; done; echo completed > result\n')
        script.chmod(0o700)
        pending.write_text(f"REPO={repo}\nAGENT=script\nSCRIPT=fixture.sh\nOUTPUT=result\n\nFixture\n")
        original = pending.read_bytes()
        home = self.runners[1]
        (home / "state/paused").touch()
        self.addCleanup((home / "state/paused").unlink, missing_ok=True)
        command = [sys.executable, str(runner), "--once", "--task", pending.stem]
        use_tmux = os.environ.get("AZ_TEST_TMUX") == "1"
        if use_tmux:
            tmux = ["tmux", "-S", str(self.stack / "queue.sock")]
            subprocess.run([*tmux, "new-session", "-d", "-s", "fixture", "exec " + shlex.join(command)],
                           env=self.env, check=True)
            self.addCleanup(subprocess.run, [*tmux, "kill-server"], capture_output=True, env=self.env)
        else:
            proc = subprocess.Popen(command, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(proc.wait, 15)
            self.addCleanup(lambda: proc.terminate() if proc.poll() is None else None)
        log = self.runners[0] / "logs/session-fixture.script.1.log"
        for _ in range(100):
            if log.is_file() and "marker" in log.read_text():
                break
            time.sleep(0.05)
        self.assertTrue(log.is_file(), "fixture runner never started")
        profile_path = self.config / "az-agents/profiles.json"
        self.addCleanup(profile_path.unlink, missing_ok=True)
        lock_before = (self.runners[0] / "state/lock").stat()
        self.assertEqual(self.call("/api/profiles/enable", "POST", {"enabled": True}, header)[0], 200)
        self.assertEqual(self.call("/api/profiles/switch", "POST", {"id": "cloud"}, header)[0], 200)
        self.assertTrue(profiles.runner_active(self.runners[0]))
        self.assertEqual((self.runners[0] / "state/lock").stat().st_ino, lock_before.st_ino)
        self.assertTrue(pending.exists())
        self.assertFalse((self.runners[0] / "state/session-paused").exists())
        if not use_tmux:
            self.assertIsNone(proc.poll())
        self.assertEqual(self.call("/api/profiles/enable", "POST", {"enabled": False}, header)[0], 200)
        profile_path.unlink()
        self.assertEqual(self.call("/api/stop-all", "POST", {}, header, auth=None)[0], 401)
        error_flag = self.stack / "fail-stop"
        error_flag.touch()
        self.addCleanup(error_flag.unlink, missing_ok=True)
        status, _, body = self.call("/api/stop-all", "POST", {}, header)
        self.assertEqual(status, 502, body)
        self.assertEqual(json.loads(body)["phase"], "stopping")
        self.assertEqual(self.call("/api/resume-all", "POST", {}, header)[0], 502)
        error_flag.unlink()
        status, _, body = self.call("/api/stop-all", "POST", {}, header)
        self.assertEqual(status, 200, body)
        if not use_tmux:
            self.assertEqual(proc.wait(10), 130)
        self.assertEqual(pending.read_bytes(), original)
        self.assertTrue(all((queue / "state/paused").exists() for queue in self.runners))
        self.assertIn("task kept pending", (repo / ".az/session-fixture.ledger.md").read_text())
        self.assertFalse((self.runners[0] / "state/session-fixture.failures").exists())
        session = self.config / "az-agents/session.json"
        self.assertEqual(stat.S_IMODE(session.stat().st_mode), 0o600)
        saved = json.loads(session.read_text())
        self.assertEqual(saved["phase"], "stopped")
        self.assertEqual(bool(saved["queues"][0]["invocation"]["tmux"]), use_tmux)
        self.assertEqual(self.models, [])
        self.assertEqual(self.call("/api/stop-all", "POST", {}, header)[0], 200)
        self.assertEqual(self.call("/api/runner/resume", "POST", {}, header)[0], 409)
        (repo / "allow").touch()
        status, _, body = self.call("/api/resume-all", "POST", {}, header)
        self.assertEqual(status, 200, body)
        for _ in range(100):
            if (self.runners[0] / "done/session-fixture.md").exists():
                break
            time.sleep(0.05)
        self.assertEqual((self.runners[0] / "done/session-fixture.md").read_bytes(), original)
        self.assertFalse((self.runners[0] / "state/paused").exists())
        self.assertTrue((home / "state/paused").exists())
        self.assertFalse(session.exists())
        self.assertEqual((self.stack / "actions.log").read_text().splitlines(),
                         ["compose stop -t 20", "compose start open-webui qdrant"])
        self.assertEqual(self.call("/api/resume-all", "POST", {}, header)[0], 200)


class BackupSnapshots(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        scope = patch.dict(os.environ, HOME=directory.name, XDG_CONFIG_HOME=str(self.base / "config"),
                           XDG_STATE_HOME=str(self.base / "state"), XDG_DATA_HOME=str(self.base / "data"),
                           AZ_LOG_DIR=str(self.base / "logs"), WSL_DISTRO_NAME="")
        scope.start()
        self.addCleanup(scope.stop)
        queues = patch("backups.runner_homes", return_value=[self.base / "runner"])
        queues.start()
        self.addCleanup(queues.stop)
        (self.base / "runner/pending").mkdir(parents=True)
        (self.base / "runner/pending/task.md").write_text("REPO=/tmp/demo\n")
        config = backups.config_dir()
        config.mkdir(parents=True)
        (config / "agents.json").write_text('{"active": true}\n')
        (config / "secrets.env").write_text("PLACEHOLDER=demo-value\n")
        source = self.base / "source"
        source.mkdir()
        (source / "sample.txt").write_text("A simple fixture.\n")
        (source / ".env").write_text("PLACEHOLDER=demo-value\n")
        (source / "linked").symlink_to(config / "secrets.env")
        self.data = backups.settings() | {"destination": str(self.base / "copies"),
                                         "enabled": True, "keep": 1, "sources": ["settings", "queue", "folders"],
                                         "folders": [str(source)]}

    def test_snapshot_restoration_integrity_and_retention(self):
        backups.action("configure", self.data.copy())
        with patch("backups.scan") as scan:
            first = backups.action("run", {})
            self.assertEqual(first["status"], "created")
            scan.assert_called_once()
            self.assertEqual(backups.action("verify", {"id": first["id"]})["status"], "verified")
            root = Path(self.data["destination"])
            self.assertTrue((root / first["id"] / "SHA256SUMS").read_text())
            restore = self.base / "recovered"
            request = {"id": first["id"], "destination": str(restore)}
            self.assertEqual(backups.action("restore", request)["status"], "restored")
            self.assertTrue((restore / "data/settings/agents.json").exists())
            self.assertTrue((restore / "data/queue/1-runner/pending/task.md").exists())
            self.assertTrue((restore / "data/folders/1-source/sample.txt").exists())
            self.assertFalse(any(path.name in (".env", "secrets.env", "linked") for path in restore.rglob("*")))
            with self.assertRaisesRegex(backups.BackupError, "exists"):
                backups.action("restore", request)
            (root / first["id"] / "data/settings/agents.json").write_text("{}")
            with self.assertRaisesRegex(backups.BackupError, "integrity"):
                backups.action("verify", {"id": first["id"]})
            unrelated = root / "untouched"
            unrelated.mkdir()
            second = backups.action("run", {})
            self.assertEqual(second["removed"], [first["id"]])
            self.assertTrue(unrelated.is_dir())
            self.assertEqual(len(backups.action("list", {})["snapshots"]), 1)

    def test_schedule_single_attempt_and_failed_state(self):
        self.data.update(schedule="weekly", time="08:30", weekday=0)
        backups.action("configure", self.data.copy())
        with patch("backups.datetime") as clock, patch("backups.scan", side_effect=backups.BackupError("secret-found")):
            clock.now.return_value = datetime(2026, 11, 30, 8, 29)
            self.assertEqual(backups.action("tick", {})["status"], "idle")
            clock.now.return_value = datetime(2026, 11, 30, 8, 30)
            self.assertEqual(backups.action("tick", {}), {"status": "failed", "error": "secret-found"})
            self.assertEqual(backups.action("tick", {})["status"], "idle")
            self.assertTrue(backups.action("status", {})["last"]["scheduled"])
            self.assertEqual(backups.action("list", {})["snapshots"], [])

    def test_opt_in_and_active_source_overlap(self):
        with self.assertRaisesRegex(backups.BackupError, "consent"):
            backups.action("configure", self.data | {"secrets": True})
        with self.assertRaisesRegex(backups.BackupError, "overlap"):
            backups.action("configure", self.data | {"destination": str(self.base / "runner/copies")})
        backups.action("configure", self.data | {"secrets": True, "confirm_secrets": True})
        result = backups.action("run", {})
        self.assertEqual(result["status"], "created")
        snapshot = Path(self.data["destination"]) / result["id"]
        self.assertTrue((snapshot / "data/settings/secrets.env").is_file())
        self.assertTrue((snapshot / "data/folders/1-source/.env").is_file())
        with backups.lock():
            with self.assertRaisesRegex(backups.BackupError, "busy"):
                backups.action("run", {})

    def test_mirror_and_bundle_from_local_git_fixture(self):
        source = self.base / "repository"
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        (source / "note.txt").write_text("A committed fixture.\n")
        subprocess.run(["git", "-C", str(source), "add", "note.txt"], check=True)
        subprocess.run(["git", "-C", str(source), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Fixture"], check=True)
        subprocess.run(["git", "-C", str(source), "tag", "fixture"], check=True)
        run = backups.command

        def local_git(args, **kwargs):
            if args[:3] == ["git", "-c", "credential.helper=!gh auth git-credential"]:
                args = [*args[:-2], str(source), args[-1]]
            return run(args, **kwargs)

        backups.action("configure", self.data | {"sources": ["github"]})
        with patch("backups.command", side_effect=local_git), patch("backups.github_repositories", return_value=["fixture/demo"]), patch("backups.scan"):
            result = backups.action("run", {})
            self.assertEqual(result["status"], "created")
            snapshot = Path(self.data["destination"]) / result["id"]
            mirror = snapshot / "data/github/fixture/demo.git"
            bundle = mirror.with_suffix(".bundle")
            self.assertIn("refs/tags/fixture", backups.git(mirror, "bundle", "list-heads", str(bundle)))
            self.assertEqual(backups.verify(snapshot)["status"], "verified")

    @unittest.skipUnless(shutil.which("gitleaks"), "requires Gitleaks")
    def test_filtered_sources_use_real_scanner_before_publication(self):
        source = self.base / "repository"
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        marker = "fixture-private-marker"
        tracked = source / "sample.txt"
        tracked.write_text(f"A line containing {marker}.\n")
        git = ["git", "-C", str(source), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
        subprocess.run([*git, "add", "sample.txt"], check=True)
        subprocess.run([*git, "commit", "-qm", "First fixture revision"], check=True)
        tracked.write_text("The next revision omits the marker.\n")
        subprocess.run([*git, "commit", "-qam", "Second fixture revision"], check=True)
        with self.assertRaisesRegex(backups.BackupError, "secret-found"):
            backups.scan(source, "git", [marker])

        self.data["sources"] = ["folders"]
        backups.action("configure", self.data.copy())
        tracked = self.base / "source/sample.txt"
        tracked.write_text(f"A line containing {marker}.\n")
        with patch("backups.known_secrets", return_value=[marker]):
            self.assertEqual(backups.action("run", {})["error"], "secret-found")
        self.assertEqual(list(Path(self.data["destination"]).iterdir()), [])


class ProfileLogic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        environment = patch.dict(os.environ, {"HOME": tmp.name, "XDG_CONFIG_HOME": str(self.root / "config"),
                                              "LOCAL_AI": "on", "AZ_NO_DESKTOP_LAUNCH": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def test_roundtrip_and_registry_overlay(self):
        registry = executors.load()
        self.assertTrue(executors.configured("qwen", registry["qwen"]))
        enabled = profiles.action("enable", {"enabled": True})
        self.assertEqual(enabled["active"], "minimal")
        self.assertFalse(executors.configured("qwen", registry["qwen"]))
        self.assertEqual(executors.ordered(registry)[:2], ["codex", "claude"])
        copied = profiles.action("copy", {"id": "local", "name": "Локальный профиль"})
        ident = copied["profiles"][-1]["id"]
        values = profiles.preset(("ollama",), ("runner",), ("qwen", "claude"), True) | {"name": "Fixture"}
        with self.assertRaisesRegex(profiles.ProfileError, "stale"):
            profiles.action("edit", {"id": ident, "revision": enabled["revision"], "profile": values})
        edited = profiles.action("edit", {"id": ident, "revision": copied["revision"], "profile": values})
        with patch("profiles.start_service", return_value="started") as launch:
            switched = profiles.action("switch", {"id": ident})
        launch.assert_called_once_with("ollama")
        self.assertEqual(switched["revision"], edited["revision"] + 1)
        self.assertTrue(executors.configured("qwen", registry["qwen"]))
        self.assertEqual(executors.ordered(registry)[:2], ["qwen", "claude"])
        removed = profiles.action("delete", {"id": ident, "revision": switched["revision"]})
        self.assertEqual(removed["active"], "minimal")
        profiles.action("enable", {"enabled": False})
        self.assertTrue(executors.configured("qwen", registry["qwen"]))
        self.assertFalse(executors.registry_path().exists())

    def test_validation_and_failed_component_are_recoverable(self):
        profiles.action("enable", {"enabled": True})
        for key, value in (("order", ["unrecognized"]), ("sections", ["unknown"]), ("services", ["--build"]),
                           ("models", ["qwen"]), ("services", ["ollama"])):
            with self.subTest(key=key, value=value), self.assertRaises(profiles.ProfileError):
                profiles.action("create", {"profile": profiles.preset() | {"name": "Test", key: value}})
        with profiles.lock("profiles.lock"), self.assertRaisesRegex(profiles.ProfileError, "busy"):
            profiles.action("switch", {"id": "work"})
        with patch("profiles.start_service", side_effect=(TimeoutError(), "started")):
            result = profiles.action("switch", {"id": "work"})
        self.assertEqual(result["launch"]["services"], {"qdrant": "unavailable", "searxng": "started"})
        self.assertEqual(profiles.summary()["active"], "work")
        with profiles.lock("session.lock"), patch("profiles.start_service") as launch:
            self.assertEqual(profiles.action("switch", {"id": "work"})["launch"]["services"]["qdrant"], "deferred")
            launch.assert_not_called()

    def test_model_warmup_preserves_runner_and_existing_model(self):
        queue = self.root / "queue"
        (queue / "state").mkdir(parents=True)
        records = [{"name": "fixture:latest"}]
        with patch("status.runner_homes", return_value=[queue]), patch("models.local_models", return_value=records), \
             patch("profiles.ollama") as ollama:
            with (queue / "state/lock").open("a") as runner:
                fcntl.flock(runner, fcntl.LOCK_EX)
                self.assertEqual(profiles.warm_models(["fixture"]), {"fixture": "deferred"})
                ollama.assert_not_called()
            ollama.return_value = {"models": [{"name": "other:latest"}]}
            self.assertEqual(profiles.warm_models(["fixture"]), {"fixture": "deferred"})
            ollama.assert_called_once_with("ps")
            ollama.reset_mock()
            ollama.return_value = {"models": []}
            self.assertEqual(profiles.warm_models(["fixture", "missing"]), {"fixture": "started", "missing": "unavailable"})
            self.assertEqual(ollama.call_args.args, ("generate", {"model": "fixture:latest", "keep_alive": "5m", "stream": False}))


class Translations(unittest.TestCase):
    def test_en_and_ru_have_the_same_keys_and_cover_the_ui(self):
        en = json.loads((STATIC / "i18n/en.json").read_text())
        ru = json.loads((STATIC / "i18n/ru.json").read_text())
        self.assertEqual(set(en), set(ru))
        used = set(re.findall(r'data-i18n="([\w.]+)"', (STATIC / "index.html").read_text()))
        script = (STATIC / "app.js").read_text() + (STATIC / "settings.js").read_text()
        used |= set(re.findall(r'\bt\("([\w.]+)"', script))
        accounts = (STATIC / "accounts.js").read_text()
        used |= {f"accounts.{key}" for key in re.findall(r'\baw\("([\w.]+)"', accounts + script)}
        runner = (STATIC / "runner.js").read_text()
        used |= {f"runnerWindow.{key}" for key in re.findall(r'\brw\("([\w.]+)"', runner)}
        models = (STATIC / "models.js").read_text()
        used |= {f"models.{key}" for key in re.findall(r'\bmw\("([\w.]+)"', models)}
        doctor_js = (STATIC / "doctor.js").read_text()
        used |= {f"doctor.{key}" for key in re.findall(r'\bdr\("([\w.]+)"', doctor_js)}
        used |= {f"doctor.group.{name}" for name in re.findall(r'"(\w+)"', re.search(
            r"const DOCTOR_GROUPS = \[(.*?)\]", doctor_js).group(1))}
        codes = set(re.findall(r'finding\("[a-z]+", "([a-z0-9-]+)"', (ROOT / "agents/doctor.py").read_text()))
        used |= {f"doctor.f.{code}.{part}" for code in codes | {"check-error"} for part in ("title", "why")}
        sections = re.findall(r'"(\w+)"', re.search(r"const SECTIONS = \[(.*?)\]", script).group(1))
        used |= {f"nav.{name}" for name in sections}
        used |= {f"agent.{name}" for name in ("running", "ok", "unknown", "off", "quota", "auth", "network",
                                               "execution", "unavailable")}
        backup_js = (STATIC / "backups.js").read_text()
        used |= {f"backups.{key}" for key in re.findall(r'\bbk\("([\w.]+)"', backup_js)}
        profile_js = (STATIC / "profiles.js").read_text()
        used |= {f"profiles.{key}" for key in re.findall(r'\bpf\("([\w.]+)"', profile_js)}
        self.assertEqual(tuple(sections), profiles.SECTIONS)
        self.assertLessEqual(used, set(en))

    def test_frontend_has_no_external_resources(self):
        for path in STATIC.rglob("*"):
            if path.suffix in (".html", ".js", ".css"):
                with self.subTest(path=path.name):
                    self.assertNotRegex(path.read_text(), r"(?:src|href)=[\"']?(?:https?:)?//")
                    self.assertNotIn("innerHTML", path.read_text())


class SideBySideInstall(unittest.TestCase):
    def test_linux_install_keeps_classic_files_and_uninstalls_cleanly(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            classic = home / ".local/share/az-ai-center/runtime.classic"
            classic.mkdir(parents=True)
            (classic / ".az-center-runtime").touch()
            (home / ".local/bin").mkdir(parents=True)
            (home / ".local/bin/az-agents").write_text("classic\n")
            env = {key: value for key, value in os.environ.items()
                   if key not in ("WSL_DISTRO_NAME", "WSL_INTEROP", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
                                  "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")}
            env["HOME"] = temp
            script = ROOT / "launcher/web/install.sh"
            run = lambda *args: subprocess.run(["bash", script, *args], env=env, capture_output=True,
                                               text=True, timeout=60)
            for _ in range(3):  # repeated installs retain installed versions
                result = run("--browser-only")
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            web = home / ".local/share/az-ai-center/web"
            self.assertEqual(len(list(web.glob("runtime.*"))), 3)
            current = (web / "current").resolve()
            for name in ("agents/az-agents.sh", "agents/status.py", "launcher/web/server.py",
                         "launcher/web/static/index.html", "LICENSE", "THIRD_PARTY_LICENSES.md"):
                self.assertTrue((current / name).is_file(), name)
            desktop = (home / ".local/share/applications/az-ai-center-new.desktop").read_text()
            self.assertIn("Name=AZ AI Center\n", desktop)
            self.assertIn("--browser", desktop)
            unit = home / ".config/systemd/user/az-ai-center-new.service"
            self.assertTrue(unit.is_file())
            self.assertFalse((unit.parent / "graphical-session.target.wants" / unit.name).exists())
            self.assertIn(str(web / "current/launcher/web/app.py"), desktop)
            self.assertEqual((home / ".local/bin/az-agents").read_text(), "classic\n")
            self.assertTrue(classic.is_dir())
            result = run("--uninstall")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(web.exists())
            self.assertFalse(unit.exists())
            self.assertFalse((home / ".local/share/applications/az-ai-center-new.desktop").exists())
            self.assertTrue(classic.is_dir())
            self.assertEqual((home / ".local/bin/az-agents").read_text(), "classic\n")

    def test_windows_installer_never_targets_the_classic_window(self):
        text = "\n".join(line for line in (ROOT / "launcher/web/install-windows.ps1").read_text().splitlines()
                         if not line.lstrip().startswith("#"))
        self.assertIn("'AZ AI Center New'", text)
        self.assertIn("$name = 'AZ AI Center (new)'", text)
        self.assertIn("Refusing to use the classic AZ AI Center folder", text)
        for forbidden in ("launcher.ps1", "AZ AI Center.exe", "AZ AI Center.lnk"):
            self.assertNotIn(forbidden, text)

    def test_classic_window_files_unchanged_by_this_branch(self):
        out = subprocess.run(["git", "-C", ROOT, "diff", "--name-only", "origin/main", "--", "launcher/windows"],
                             capture_output=True, text=True)
        if out.returncode:
            self.skipTest("origin/main unavailable")
        self.assertEqual(out.stdout.strip(), "")


class WebUpdateTests(unittest.TestCase):
    tag = "v3.0.10"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        home = self.root / "home"
        self.data = self.root / "data"
        self.installation = updates.Installation(self.data / "az-ai-center/web")
        self.env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(self.data),
                        XDG_CONFIG_HOME=str(self.root / "config"), XDG_STATE_HOME=str(self.root / "state"),
                        AZ_CENTER_ROOT=str(ROOT), RUNNER_HOME=str(self.root / "queue"))
        self.settings = Path(self.env["XDG_CONFIG_HOME"]) / "az-agents/ui.json"
        self.settings.parent.mkdir(parents=True)
        self.settings.write_bytes(b'{"lang":"ru","theme":"light"}\n')
        self.queue = Path(self.env["RUNNER_HOME"])
        self.queue.mkdir()
        (self.queue / "sentinel").write_text("untouched")
        self.previous = self.installation.root / "runtime.previous_build"
        for directory in ("agents", "launcher/web"):
            shutil.copytree(ROOT / directory, self.previous / directory, ignore=shutil.ignore_patterns("__pycache__"))
        (self.previous / updates.VERSION_FILE).unlink()
        server = self.previous / "launcher/web/server.py"
        server.write_text(server.read_text().replace("VERSION = updates.runtime_version(CENTER_ROOT)",
                                                     'VERSION = "0.1.0-18a4"'))
        (self.previous / updates.MARKER).touch()
        self.installation.link.symlink_to(self.previous)
        self.asset = updates.asset_name(self.tag)

    def build_release(self, *overrides):
        content = {}
        for path in ROOT.glob("**/*"):
            relative = PurePosixPath(path.relative_to(ROOT).as_posix())
            if path.is_file() and updates.runtime_file(relative):
                content[str(relative)] = path.read_bytes()
        content[updates.VERSION_FILE] = json.dumps({"version": self.tag}).encode()
        content["agents/README.md"] = b"updated agents"
        content["launcher/web/README.md"] = b"updated launcher"
        content.update(overrides)
        archive = self.root / self.asset
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, data in content.items():
                bundle.writestr(name, data)
        return archive.read_bytes()

    def fake_transport(self, data=b"", digest=None, names=None, tag=None):
        notes = "Changes in this fixture"
        tag = tag or self.tag
        if names is None:
            names = [self.asset, self.asset + ".sha256"]
        metadata = {"tag_name": tag, "body": notes, "assets": [{"name": name} for name in names]}
        checksum = (digest or hashlib.sha256(data).hexdigest()) + "  " + self.asset + "\n"
        base = f"https://github.com/{updates.REPOSITORY}/releases/download/{tag}/{self.asset}"
        replies = {updates.LATEST: json.dumps(metadata).encode(), base: data,
                   base + ".sha256": checksum.encode()}

        def open_fixture(request, timeout):
            return BytesIO(replies[request.full_url])

        return patch("updates.build_opener", side_effect=lambda *handlers: (
            build_opener(*handlers) if isinstance(handlers[0], ProxyHandler) else
            SimpleNamespace(open=open_fixture)))

    def test_release_notes_and_numeric_comparison_offline(self):
        with self.fake_transport():
            result = updates.release_info("v3.0.9")
            self.assertEqual(result, {"status": "available", "latest": self.tag, "installed": "v3.0.9",
                                      "notes": "Changes in this fixture"})
            self.assertEqual(updates.release_info(self.tag)["status"], "current")
            self.assertEqual(updates.release_info("v3.1.0")["status"], "current")
        with self.fake_transport(names=[]):
            self.assertEqual(updates.release_info("0.1.0-18a4")["status"], "no-package")

    def test_verified_update_and_rollback_preserve_app_and_settings(self):
        original_agent = (self.previous / "agents/README.md").read_bytes()
        original_web = (self.previous / "launcher/web/README.md").read_bytes()
        with self.fake_transport(self.build_release()):
            self.assertEqual(self.installation.apply(self.tag)["status"], "updated")
        installed = self.installation.current()
        self.assertEqual((installed / "agents/README.md").read_bytes(), b"updated agents")
        for name in updates.LICENSE_FILES:
            self.assertEqual((installed / name).read_bytes(), (ROOT / name).read_bytes())
        self.assertEqual((installed / "launcher/web/README.md").read_bytes(), b"updated launcher")
        cli = ["bash", str(ROOT / "agents/az-agents.sh"), "update"]
        result = json.loads(subprocess.check_output(cli + ["list"], env=self.env))
        self.assertEqual([entry["version"] for entry in result["versions"]], [self.tag, "0.1.0-18a4"])
        result = json.loads(subprocess.check_output(cli + ["rollback", self.previous.name], env=self.env))
        self.assertEqual(result["status"], "rolled-back")
        self.assertEqual(self.installation.current(), self.previous)
        self.assertEqual((self.previous / "agents/README.md").read_bytes(), original_agent)
        self.assertEqual((self.previous / "launcher/web/README.md").read_bytes(), original_web)
        self.assertEqual((installed / "agents/README.md").read_bytes(), b"updated agents")
        self.assertEqual(self.settings.read_bytes(), b'{"lang":"ru","theme":"light"}\n')
        self.assertEqual(list(self.queue.iterdir()), [self.queue / "sentinel"])
        self.assertEqual((self.queue / "sentinel").read_text(), "untouched")

    def test_web_rollback_exits_old_server_after_reply(self):
        with self.fake_transport(self.build_release()):
            self.installation.apply(self.tag)
        server = self.installation.link / "launcher/web/server.py"
        info = self.settings.parent / "ui-server.json"
        with subprocess.Popen([sys.executable, server, "serve", "--port", "0"], env=self.env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            try:
                for _ in range(100):
                    if info.exists() or process.poll() is not None:
                        break
                    time.sleep(0.05)
                port = json.loads(info.read_text())["port"]
                token = (info.parent / "ui-token").read_text().strip()
                request = Request(f"http://127.0.0.1:{port}/api/updates/rollback",
                                  data=json.dumps({"runtime": self.previous.name}).encode(),
                                  headers={"Authorization": f"Bearer {token}", "X-AZ-UI": "1"})
                with OPENER.open(request, timeout=20) as response:
                    self.assertEqual(json.load(response)["installed"], "0.1.0-18a4")
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
        self.assertFalse(info.exists())
        self.assertEqual(self.installation.current(), self.previous)
        self.assertEqual(self.settings.read_bytes(), b'{"lang":"ru","theme":"light"}\n')

    def test_failed_updates_leave_previous_version_active(self):
        cases = (
            ("checksum", (), "0" * 64),
            ("archive", (("manifest.txt", b"unsupported"),), None),
            ("version", ((updates.VERSION_FILE, b'{"version":"v3.0.2"}'),), None),
            ("health", (("launcher/web/server.py", b"raise SystemExit(1)"),), None),
        )
        for error, changes, digest in cases:
            with self.subTest(error=error), self.fake_transport(self.build_release(*changes), digest):
                with self.assertRaisesRegex(updates.UpdateError, error):
                    self.installation.apply(self.tag)
                self.assertEqual(self.installation.current(), self.previous)
                self.assertEqual(list(self.installation.root.glob("runtime.*")), [self.previous])
        with self.fake_transport(self.build_release()), patch.object(
                self.installation, "activate", side_effect=OSError("fixture failure")):
            with self.assertRaises(OSError):
                self.installation.apply(self.tag)
            self.assertEqual(self.installation.current(), self.previous)
            self.assertEqual(list(self.installation.root.glob("runtime.*")), [self.previous])

    def test_update_lock_blocks_concurrent_changes(self):
        with self.installation.transaction():
            with self.assertRaisesRegex(updates.UpdateError, "busy"):
                self.installation.apply(self.tag)



if __name__ == "__main__":
    unittest.main()


class DesktopLaunchGuardTests(unittest.TestCase):
    """Automated runs must never open VS Code, terminals or Explorer on the owner's desktop."""

    def setUp(self):
        import importlib, tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name})
        self.env.start(); self.addCleanup(self.env.stop)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "launcher" / "web"))
        import desktop
        self.desktop = importlib.reload(desktop)

    def test_automated_runs_never_start_programs(self):
        with patch.dict(os.environ, {"AZ_NO_DESKTOP_LAUNCH": "1"}), \
             patch.object(self.desktop.subprocess, "Popen") as popen, \
             patch.object(self.desktop.subprocess, "run") as run, \
             patch.object(self.desktop, "windows_script") as script:
            for _ in range(5):
                self.desktop.launch([["code", "."]], "/tmp")
                self.desktop.open_folder("/tmp")
                self.assertEqual(self.desktop.choose_folder(), "")
            popen.assert_not_called()
            run.assert_not_called()
            script.assert_not_called()
        log = Path(self.tmp.name, "az-agents", "desktop-launches.log").read_text().splitlines()
        self.assertEqual(len(log), 15)
        self.assertEqual(json.loads(log[-1])["kind"], "choose-folder")
        self.assertIn("automated-run", log[0])

    def test_repeated_identical_launch_runs_once(self):
        with patch.dict(os.environ, {"AZ_NO_DESKTOP_LAUNCH": ""}), \
             patch.object(self.desktop.subprocess, "Popen") as popen, \
             patch.object(self.desktop, "windows_script") as script, \
             patch.object(self.desktop.shutil, "which", return_value="/usr/bin/xterm"), \
             patch.object(self.desktop, "WSL", None):
            for _ in range(5):
                self.desktop.launch([["code", "."]], "/tmp")
            self.assertEqual(popen.call_count + script.call_count, 1)


class LauncherIconTests(unittest.TestCase):
    def test_icon_has_all_windows_sizes(self):
        """Explorer large icons need 256 px; a single 64 px frame shows up as a tiny square."""
        data = (Path(__file__).resolve().parents[1] / "launcher/web/az-ai-center.ico").read_bytes()
        count = int.from_bytes(data[4:6], "little")
        sizes = {(data[6 + 16 * i] or 256) for i in range(count)}
        self.assertTrue({16, 32, 48, 256} <= sizes, sizes)


class SingleInstanceTests(unittest.TestCase):
    def test_second_launch_asks_running_copy(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "launcher" / "web"))
        import importlib
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
            import app
            app = importlib.reload(app)
            if app.WINDOWS:
                self.skipTest("POSIX lock path")
            self.assertTrue(app.acquire_single_instance())
            # A second process would fail to lock; simulate its request and an answering first copy.
            state = {"quitting": False}
            calls = []
            window = SimpleNamespace(show=lambda: calls.append("show"), restore=lambda: calls.append("restore"),
                                     load_url=lambda url: calls.append(url), on_top=False)
            app.watch_show_requests(window, "http://127.0.0.1:1/?token=t", state)
            self.assertTrue(app.ask_running_instance("doctor"))
            state["quitting"] = True
            self.assertIn("show", calls)
            self.assertTrue(any("view=doctor" in str(c) for c in calls))
