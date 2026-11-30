"""Doctor checks on fixtures (normal and problem), idempotent fixes, and a report without secrets."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents"))
import doctor  # noqa: E402

GIB = 1024 ** 3


def ids(rows):
    return {row["id"]: row for row in rows}


class DoctorFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.config = self.base / "config"
        (self.config / "az-agents").mkdir(parents=True, mode=0o700)
        self.env = patch.dict(os.environ, {
            "HOME": str(self.base), "XDG_CONFIG_HOME": str(self.config),
            "XDG_DATA_HOME": str(self.base / "data"), "XDG_STATE_HOME": str(self.base / "state")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)

    def runner_home(self, name="az-runner"):
        home = self.base / name
        for folder in ("pending", "done", "failed", "state", "logs"):
            (home / folder).mkdir(parents=True, exist_ok=True)
        return home

    def task(self, home, name, header="REPO=/tmp\nOUTPUT=out.md", body="Do it.", folder="pending"):
        (home / folder / f"{name}.md").write_text(f"{header}\n\n{body}\n", encoding="utf-8")


class SystemChecks(DoctorFixture):
    def test_wsl_ready_wsl1_interop_and_linux(self):
        with patch.object(doctor, "wsl_host", return_value=True), \
             patch.object(doctor, "wsl_state", return_value=("ready", {"distro": "Ubuntu", "windows": "10.0.1", "generation": "2"})):
            self.assertEqual(doctor.check_wsl()[0]["state"], "ok")
        with patch.object(doctor, "wsl_host", return_value=True), \
             patch.object(doctor, "wsl_state", return_value=("wsl1", {"distro": "Ubuntu", "windows": "10.0.1", "generation": "1"})):
            row = doctor.check_wsl()[0]
            self.assertEqual((row["id"], row["state"], row["fix"]["section"]), ("wsl1", "problem", "setup"))
        with patch.object(doctor, "wsl_host", return_value=True), \
             patch.object(doctor, "wsl_state", return_value=("unknown", {"windows": ""})):
            self.assertEqual(doctor.check_wsl()[0]["id"], "windows-interop")
        with patch.object(doctor, "wsl_host", return_value=False):
            self.assertEqual(doctor.check_wsl()[0]["id"], "linux")

    def test_disks_normal_low_and_full(self):
        cases = {200 * GIB: ("disk-ok", "ok"), 12 * GIB: ("disk-low", "warning"), 2 * GIB: ("disk-full", "problem")}
        for free, (code, state) in cases.items():
            with patch.object(doctor, "wsl_host", return_value=False), \
                 patch.object(doctor, "disk_usage", return_value={"total": 500 * GIB, "free": free}):
                row = doctor.check_disks()[0]
                self.assertEqual((row["id"], row["state"]), (code, state))
        with patch.object(doctor, "wsl_host", return_value=False), patch.object(doctor, "disk_usage", return_value=None):
            self.assertEqual(doctor.check_disks()[0]["id"], "disk-unknown")

    def test_memory_and_vram(self):
        with patch.object(doctor, "meminfo", return_value={"MemTotal": 32 * GIB, "MemAvailable": 20 * GIB}), \
             patch.object(doctor, "gpu_memory", return_value=[{"name": "GPU", "total": 8192, "used": 1024}]):
            self.assertEqual([row["id"] for row in doctor.check_memory()], ["memory-ok", "vram-ok"])
        with patch.object(doctor, "meminfo", return_value={"MemTotal": 16 * GIB, "MemAvailable": GIB // 2}), \
             patch.object(doctor, "gpu_memory", return_value=[{"name": "GPU", "total": 8192, "used": 8000}]):
            rows = ids(doctor.check_memory())
            self.assertEqual(rows["memory-low"]["state"], "problem")
            self.assertEqual(rows["vram-full"]["state"], "warning")
        with patch.object(doctor, "meminfo", return_value={"MemTotal": 4 * GIB, "MemAvailable": 3 * GIB}), \
             patch.object(doctor, "gpu_memory", return_value=None):
            self.assertEqual(set(ids(doctor.check_memory())), {"memory-small", "vram-none"})


class ToolAndServiceChecks(DoctorFixture):
    def test_tools(self):
        with patch.object(doctor, "which", side_effect=lambda name: f"/usr/bin/{name}"):
            self.assertEqual(doctor.check_tools()[0]["state"], "ok")
        with patch.object(doctor, "which", side_effect=lambda name: None if name in ("gh", "tmux") else "/bin/x"):
            row = doctor.check_tools()[0]
            self.assertEqual((row["state"], row["vars"]["missing"]), ("problem", "gh, tmux"))

    def test_accounts(self):
        states = {"claude": "signed-in", "codex": "signed-out", "github": "missing"}
        with patch.object(doctor, "cli_status", side_effect=lambda ident: {"id": ident, "state": states[ident]}):
            rows = doctor.check_accounts()
        self.assertEqual([row["id"] for row in rows], ["signed-in", "signed-out", "cli-missing"])
        self.assertEqual(rows[1]["fix"], {"id": "open:accounts", "kind": "open", "section": "accounts"})

    def test_ollama(self):
        cases = [({"state": "ready", "models": ["a"], "cli": True}, "ollama-ok"),
                 ({"state": "ready", "models": [], "cli": True}, "ollama-no-models"),
                 ({"state": "down", "cli": True}, "ollama-down"),
                 ({"state": "down", "cli": False}, "ollama-missing"),
                 ({"state": "unknown", "cli": True}, "ollama-unhealthy")]
        for status, code in cases:
            with patch.object(doctor, "ollama_status", return_value=status):
                self.assertEqual(doctor.check_ollama()[0]["id"], code)
        with patch.object(doctor, "ollama_status", return_value={"state": "down", "cli": True}):
            self.assertEqual(doctor.check_ollama()[0]["fix"]["kind"], "auto")

    def test_services(self):
        with patch.object(doctor, "service_state", side_effect=lambda port, _: "ready" if port == 3001 else "down"):
            rows = doctor.check_services()
            self.assertEqual([row["id"] for row in rows], ["services-summary"])
            self.assertEqual(rows[0]["vars"]["running"], "Open WebUI")
        with patch.object(doctor, "service_state", side_effect=lambda port, _: "waiting" if port == 4000 else "down"):
            rows = ids(doctor.check_services())
            self.assertEqual(rows["service-unhealthy"]["vars"], {"name": "LiteLLM", "port": 4000})


class RunnerAndQueueChecks(DoctorFixture):
    def snapshot(self, home, active=True, pending=(), failed=(), **current):
        return {"home": str(home), "active": active, "paused": False,
                "current": current if active else {"status": "stopped", "last": current},
                "queue": {"pending": list(pending), "done": [], "failed": list(failed)}}

    def test_runner_running_stopped_failed_holds(self):
        home = self.runner_home()
        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", return_value=[]), \
             patch.object(doctor, "runner_snapshot", return_value=self.snapshot(home, status="idle")):
            self.assertEqual([row["id"] for row in doctor.check_runners()], ["runner-running"])
        (home / "state/task-b.hold").write_text("paused")
        snap = self.snapshot(home, active=False, pending=["task-a"], failed=["task-f"], status="running", task="task-a")
        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", return_value=[]), \
             patch.object(doctor, "runner_snapshot", return_value=snap):
            rows = ids(doctor.check_runners())
        self.assertEqual(rows["runner-stopped"]["state"], "problem")
        self.assertEqual(rows["runner-stopped"]["fix"]["id"], "start-runner:az-runner")
        self.assertEqual(rows["runner-stopped"]["fix"]["kind"], "confirm")
        self.assertIn("runner-window start", rows["runner-stopped"]["fix"]["command"])
        self.assertEqual(rows["runner-interrupted"]["vars"]["task"], "task-a")
        self.assertEqual(rows["runner-failed"]["vars"]["tasks"], "task-f")
        self.assertEqual(rows["runner-holds"]["vars"]["tasks"], "task-b")

    def test_long_task_and_duplicate_runner(self):
        home = self.runner_home()
        snap = self.snapshot(home, status="running", task="slow", started_at=time.time() - 8 * 3600)
        loops = [{"pid": 101, "home": str(home.resolve()), "started": 1},
                 {"pid": 202, "home": str(home.resolve()), "started": 2}]
        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", return_value=loops), \
             patch.object(doctor, "runner_snapshot", return_value=snap), patch.object(doctor, "lock_holders", return_value={202}):
            rows = ids(doctor.check_runners())
        self.assertEqual(rows["runner-long-task"]["vars"]["task"], "slow")
        duplicate = rows["runner-duplicate"]
        self.assertEqual((duplicate["vars"]["pid"], duplicate["vars"]["keep"]), (101, 202))
        self.assertEqual(duplicate["fix"], {"id": "stop-runner:101", "kind": "confirm", "command": "kill -TERM 101"})

    def test_runner_error_and_none(self):
        home = self.runner_home()
        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", return_value=[]), \
             patch.object(doctor, "runner_snapshot", return_value={"error": "ValueError"}):
            self.assertEqual(doctor.check_runners()[0]["id"], "runner-error")
        with patch.object(doctor, "runner_homes", return_value=[]):
            self.assertEqual(doctor.check_runners()[0]["id"], "runner-none")

    def test_queue_valid_and_broken(self):
        home = self.runner_home()
        self.task(home, "done-a", folder="done")
        self.task(home, "ok-1", "REPO=/tmp\nVERIFY=true\nREQUIRES=done-a")
        with patch.object(doctor, "runner_homes", return_value=[home]):
            rows = doctor.check_queue()
        self.assertEqual([(row["id"], row["vars"]["count"]) for row in rows], [("queue-ok", 1)])
        self.task(home, "no-repo", "OUTPUT=x.md")
        self.task(home, "bad-agent", "REPO=/tmp\nOUTPUT=x\nAGENT=nobody")
        (home / "pending/binary.md").write_bytes(b"\xff\xfe\x00")
        self.task(home, "path-dep", "REPO=/tmp\nOUTPUT=x\nREQUIRES=../etc")
        self.task(home, "ghost-dep", "REPO=/tmp\nOUTPUT=x\nREQUIRES=missing-task")
        self.task(home, "loop-a", "REPO=/tmp\nOUTPUT=x\nREQUIRES=loop-b")
        self.task(home, "loop-b", "REPO=/tmp\nOUTPUT=x\nREQUIRES=loop-a")
        with patch.object(doctor, "runner_homes", return_value=[home]):
            rows = ids(doctor.check_queue())
        self.assertEqual(rows["queue-broken"]["vars"]["count"], 3)
        self.assertEqual(rows["queue-requires-invalid"]["vars"]["tasks"], "path-dep")
        self.assertEqual(rows["queue-requires-unknown"]["vars"]["tasks"], "ghost-dep → missing-task")
        self.assertEqual(rows["queue-requires-cycle"]["vars"]["tasks"], "loop-a, loop-b")
        self.assertNotIn("queue-ok", rows)


class SettingsShortcutVersionKit(DoctorFixture):
    def test_settings_permissions_invalid_and_ok(self):
        folder = self.config / "az-agents"
        for name, text in (("agents.json", "{}"), ("ui.json", "{}"), ("secrets.env", "")):
            (folder / name).write_text(text)
            (folder / name).chmod(0o600)
        self.assertEqual(doctor.check_settings()[0]["id"], "settings-ok")
        (folder / "secrets.env").chmod(0o644)
        (folder / "ui.json").write_text("{broken")
        rows = ids(doctor.check_settings())
        self.assertEqual(rows["settings-permissions"]["vars"]["files"], "secrets.env")
        self.assertEqual(rows["settings-permissions"]["fix"]["kind"], "auto")
        self.assertEqual(rows["settings-invalid"]["vars"]["file"], "ui.json")
        (folder / "linked.env").write_text("")
        (folder / "agents.json").unlink()
        (folder / "agents.json").symlink_to(folder / "linked.env")
        self.assertEqual(ids(doctor.check_settings())["settings-foreign"]["vars"]["files"], "agents.json")

    def test_shortcuts_linux_and_windows(self):
        with patch.object(doctor, "wsl_host", return_value=False):
            self.assertEqual(doctor.check_shortcuts()[0]["id"], "shortcut-missing")
            desktop = self.base / "data/applications/az-ai-center-new.desktop"
            desktop.parent.mkdir(parents=True)
            desktop.write_text("[Desktop Entry]\n")
            self.assertEqual(doctor.check_shortcuts()[0]["id"], "shortcut-ok")
        local, roaming = self.base / "win/Local", self.base / "win/Roaming"
        with patch.object(doctor, "wsl_host", return_value=True), \
             patch.object(doctor, "windows_dirs", return_value={"local": local, "roaming": roaming}):
            rows = ids(doctor.check_shortcuts())
            self.assertEqual(rows["shortcut-missing"]["vars"]["items"], "app.py, venv, Start menu")
            self.assertIn("classic-missing", rows)
            app = local / "AZ AI Center New"
            (app / "venv").mkdir(parents=True)
            (app / "app.py").write_text("")
            menu = roaming / "Microsoft/Windows/Start Menu/Programs"
            menu.mkdir(parents=True)
            (menu / "AZ AI Center (new).lnk").write_bytes(b"L")
            (local / "AZ AI Center").mkdir()
            (local / "AZ AI Center/AZ AI Center.exe").write_bytes(b"MZ")
            self.assertEqual(set(ids(doctor.check_shortcuts())), {"shortcut-ok", "classic-ok"})
        with patch.object(doctor, "wsl_host", return_value=True), patch.object(doctor, "windows_dirs", return_value=None):
            self.assertEqual(doctor.check_shortcuts()[0]["id"], "windows-interop")

    def test_shortcut_fix_needs_installer(self):
        with patch.object(doctor, "wsl_host", return_value=False):
            self.assertIsNone(doctor.check_shortcuts()[0]["fix"])
            script = doctor.installer()
            script.parent.mkdir(parents=True)
            script.write_text("#!/bin/sh\n")
            fix = doctor.check_shortcuts()[0]["fix"]
            self.assertEqual((fix["kind"], fix["terminal"]), ("confirm", True))
            self.assertEqual(doctor.apply_fix("reinstall-shortcuts", True), {"status": "terminal", "fix": "reinstall-shortcuts"})

    def test_version(self):
        with patch.object(doctor, "installation", return_value={"status": "ready", "installed": "v3.0.1",
                                                               "versions": [{}, {}]}):
            row = doctor.check_version()[0]
            self.assertEqual((row["id"], row["vars"]), ("version-ok", {"version": "v3.0.1", "count": 2}))
        with patch.object(doctor, "installation", side_effect=OSError):
            self.assertEqual(doctor.check_version()[0]["id"], "version-unmanaged")

    def test_agent_kit(self):
        import skill_kit
        present = self.base / "kit"
        present.mkdir()
        good = {"name": "kit", "type": "git", "path": str(present), "revisions": ["abc"], "license": True, "enabled": True}
        with patch.object(doctor, "kit_config", return_value=({"enabled": True, "sources": [good]}, skill_kit)):
            self.assertEqual(doctor.check_kit()[0]["id"], "kit-ok")
        broken = [dict(good, name="gone", path=str(self.base / "gone")), dict(good, name="nolicense", license=False),
                  dict(good, name="live", revisions=[])]
        with patch.object(doctor, "kit_config", return_value=({"enabled": True, "sources": broken}, skill_kit)):
            self.assertEqual([row["id"] for row in doctor.check_kit()], ["kit-source-missing", "kit-license", "kit-unpinned"])
        with patch.object(doctor, "kit_config", side_effect=ValueError):
            self.assertEqual(doctor.check_kit()[0]["id"], "kit-invalid")

    def test_failed_check_is_reported_not_raised(self):
        with patch.dict(doctor.CHECKS, {"tools": (lambda: 1 / 0,)}):
            result = doctor.run_checks(["tools"])
        self.assertEqual(result["findings"][0]["id"], "check-error")


class Fixes(DoctorFixture):
    def test_chmod_is_idempotent(self):
        folder = self.config / "az-agents"
        folder.chmod(0o755)
        secrets = folder / "secrets.env"
        secrets.write_text("DEEPSEEK_API_KEY=abc\n")
        secrets.chmod(0o644)
        first = doctor.apply_fix("chmod-settings")
        self.assertEqual((first["status"], sorted(first["changed"])), ("fixed", ["az-agents", "secrets.env"]))
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        self.assertEqual(secrets.read_text(), "DEEPSEEK_API_KEY=abc\n")
        self.assertEqual(doctor.apply_fix("chmod-settings")["status"], "already-ok")
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o600)

    def test_start_ollama_is_idempotent(self):
        state = {"up": False}
        calls = []

        def run(argv, timeout=10, env=None):
            calls.append(argv)
            state["up"] = True
            return 0, ""

        status = lambda: {"state": "ready" if state["up"] else "down", "cli": True, "models": ["m"]}  # noqa: E731
        with patch.object(doctor, "ollama_status", side_effect=status), patch.object(doctor, "run", side_effect=run):
            self.assertEqual(doctor.apply_fix("start-ollama")["status"], "fixed")
            self.assertEqual(doctor.apply_fix("start-ollama")["status"], "already-ok")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][-2:], ["stack", "only-ollama"])

    def test_start_runner_needs_confirmation_and_is_idempotent(self):
        home = self.runner_home("az-runner-test")
        self.task(home, "a")
        state = {"active": False}
        started = []

        def snapshot(_home):
            return {"home": str(home), "active": state["active"], "paused": False,
                    "current": {"status": "idle"}, "queue": {"pending": ["a"], "done": [], "failed": []}}

        def run(argv, timeout=10, env=None):
            started.append(env["RUNNER_HOME"])
            state["active"] = True
            return 0, "{}"

        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", return_value=[]), \
             patch.object(doctor, "runner_snapshot", side_effect=snapshot), patch.object(doctor, "run", side_effect=run):
            with self.assertRaises(doctor.DoctorError) as error:
                doctor.apply_fix("start-runner:az-runner-test")
            self.assertEqual(str(error.exception), "confirm")
            self.assertEqual(started, [])
            self.assertEqual(doctor.apply_fix("start-runner:az-runner-test", True)["status"], "fixed")
            self.assertEqual(doctor.apply_fix("start-runner:az-runner-test", True)["status"], "already-ok")
        self.assertEqual(started, [str(home)])

    def test_stop_duplicate_runner_is_idempotent(self):
        home = self.runner_home()
        extra = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: extra.poll() is None and extra.kill())

        def loops():
            rows = [{"pid": os.getpid(), "home": str(home.resolve()), "started": 1}]
            if extra.poll() is None:
                rows.append({"pid": extra.pid, "home": str(home.resolve()), "started": 2})
            return rows

        snap = {"home": str(home), "active": True, "paused": False, "current": {"status": "idle"},
                "queue": {"pending": [], "done": [], "failed": []}}
        with patch.object(doctor, "runner_homes", return_value=[home]), patch.object(doctor, "processes", side_effect=loops), \
             patch.object(doctor, "runner_snapshot", return_value=snap), \
             patch.object(doctor, "lock_holders", return_value={os.getpid()}), \
             patch.object(doctor.Path, "exists", lambda self: extra.poll() is None if str(self) == f"/proc/{extra.pid}"
                          else os.path.exists(self)):
            fix = f"stop-runner:{extra.pid}"
            with self.assertRaises(doctor.DoctorError):
                doctor.apply_fix(fix)
            self.assertIsNone(extra.poll())
            self.assertEqual(doctor.apply_fix(fix, True)["status"], "fixed")
            self.assertEqual(doctor.apply_fix(fix, True)["status"], "already-ok")
        self.assertIsNotNone(extra.wait(5))

    def test_unknown_fix_is_rejected(self):
        for value in ("rm-rf", "chmod-settings;id", "stop-runner:1 2", ""):
            with self.assertRaises(doctor.DoctorError):
                doctor.apply_fix(value, True)


class Report(DoctorFixture):
    def test_report_masks_secrets_and_email(self):
        folder = self.config / "az-agents"
        api_key = "sk-" + "Q" * 8 + "fixtureSecretValue123"
        odd_key = "plainValueWithoutPattern77"
        (folder / "secrets.env").write_text(f"DEEPSEEK_API_KEY={api_key}\nCUSTOM_PROVIDER_KEY={odd_key}\n")
        (folder / "secrets.env").chmod(0o600)
        ui_token = "uiTokenFixture" + "x" * 20
        (folder / "ui-token").write_text(ui_token + "\n")
        (folder / "ui.json").write_text(json.dumps({"lang": "en", "api_token": "tokenInUiJson12345"}))
        (folder / "agents.json").write_text(json.dumps({"deepseek": {"api_key_env": "DEEPSEEK_API_KEY"}}))
        home = self.runner_home()
        github = "ghp_" + "A" * 36
        log = (f"start\nuser owner@example.com pushed\nAuthorization: Bearer abcdefghijklmnop123\n"
               f"token {github}\nhttps://user:hunter2pass@example.org/repo.git\nkey={odd_key}\n"
               f"OPENAI_API_KEY={'sk-proj-' + 'ABCDEFGHIJKLMNOPQRST'}\nused {api_key} and {ui_token}\n")
        (home / "logs/task.claude.1.log").write_text(log)
        (home / "state/current.json").write_text(json.dumps({"status": "idle", "email": "me@corp.example"}))
        output = self.base / "reports"
        with patch.object(doctor, "runner_homes", return_value=[home]), \
             patch.object(doctor, "run_checks", return_value={"findings": [], "counts": {}}), \
             patch.object(doctor.stack_status, "collect", return_value={"runners": [], "who": "a@b.example"}):
            result = doctor.build_report(output)
        archive = Path(result["path"])
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
            text = "\n".join(bundle.read(name).decode() for name in names)
        self.assertNotIn("settings/secrets.env", names)
        self.assertIn("runner/az-runner/logs/task.claude.1.log", names)
        for secret in (api_key, odd_key, ui_token, github, "hunter2pass", "abcdefghijklmnop123", "tokenInUiJson12345",
                       "sk-proj-" + "ABCDEFGHIJKLMNOPQRST", "owner@example.com", "me@corp.example", "a@b.example"):
            self.assertNotIn(secret, text)
        self.assertIn("[email]", text)
        self.assertIn("pushed", text)
        self.assertNotIn(".part", " ".join(path.name for path in output.iterdir()))

    def test_redact_patterns(self):
        aws = "AKIA" + "ABCDEFGHIJKLMNOP"  # composed so secret scanners do not flag the fixture
        sample = ('{"password": "p4ss", "name": "ok"}\nexport GH_TOKEN=abc\n'
                  f"xoxb-1234567890-abcdef\n{aws}\nhf_abcdefghijklmnopqrstuvwxyz\n?api_key=zzz&x=1")
        clean = doctor.redact(sample)
        for value in ("p4ss", "=abc", "xoxb-1234567890", aws, "hf_abcdefghij", "zzz"):
            self.assertNotIn(value, clean)
        self.assertIn('"name": "ok"', clean)


class Cli(DoctorFixture):
    def test_cli_json_and_error_codes(self):
        env = dict(os.environ, PATH=os.environ["PATH"])
        out = subprocess.run([sys.executable, str(ROOT / "agents/doctor.py"), "check", "--group", "settings"],
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["groups"], ["settings"])
        bad = subprocess.run([sys.executable, str(ROOT / "agents/doctor.py"), "fix", "nonsense"],
                             env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((bad.returncode, json.loads(bad.stdout)), (1, {"error": "unknown-fix"}))


if __name__ == "__main__":
    unittest.main()
