"""Functional setup checks using local tool, account, disk and OS fixtures."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents"))
import accounts
import setup_wizard as setup


class SetupWizard(unittest.TestCase):
    def setup_rows(self, present):
        ready = "ready" if present else "missing"

        def mocked_probe(*command):
            if command[0] == "git":
                value = "!/usr/bin/gh auth git-credential" if command[-1].endswith(".helper") else "fixture"
                return (0, value) if present else (1, "")
            output = {
                ("wsl.exe", "--status"): (0, ""),
                ("wsl.exe", "--list", "--verbose"): (0, "* Ubuntu  Running  2" if present else "Debian Stopped 2"),
                ("cmd.exe", "/d", "/c", "ver"): (0, "Microsoft Windows [Version 10.0.26100.1]"),
                ("code", "--list-extensions"): (0, "continue.continue\n") if present else (127, ""),
                ("docker", "compose", "version"): (0, "") if present else (127, ""),
                ("ollama", "ps"): (0, "gemma3:1b 100% GPU"),
            }
            return output[command]

        config = {"sources": [{"name": "az-agent-kit", "url": setup.SOURCES["kit"], "license": True,
                               "revisions": [setup.KIT_REF]}] if present else []}
        with (patch.dict(os.environ, {"WSL_DISTRO_NAME": "Ubuntu"}),
              patch.object(setup, "probe", side_effect=mocked_probe),
              patch.object(setup.shutil, "which", side_effect=lambda name: f"/fixture/bin/{name}" if present else None),
              patch.object(setup, "node_path", return_value=Path("/fixture/bin") if present else None),
              patch("accounts.probe", side_effect=lambda argv: Mock(
                  returncode=0, stdout={"claude": '{"loggedIn": true}', "codex": "Logged in using ChatGPT",
                                       "gh": "Logged in to github.com"}[argv[0]], stderr="")),
              patch("models.gpu_memory", return_value=[{}] if present else []),
              patch("models.local_models", return_value=[{"name": setup.GEMMA}] if present else []),
              patch("skill_kit.config", return_value=config),
              patch.object(Path, "is_file", return_value=present)):
            result = setup.check()
        return result["resume"], {row["id"]: row for row in result["steps"]}

    def test_absent_tools_and_prerequisites(self):
        resume, rows = self.setup_rows(False)
        self.assertEqual(resume, "wsl")
        self.assertEqual(set(rows), set(setup.SOURCES))
        for step in ("wsl", "base", "node", "claude", "github", "ollama", "kit", "docker", "vscode", "aider"):
            with self.subTest(step=step):
                self.assertEqual((rows[step]["state"], rows[step]["action"]), ("missing", "install"))
        self.assertEqual(tuple(rows["base"]["details"]["missing"]), setup.BASE)
        self.assertEqual(rows["codex"]["status"], "needs-node")
        self.assertEqual(rows["git"]["status"], "needs-github")
        self.assertEqual(rows["model"]["status"], "needs-ollama")
        self.assertEqual(rows["continue"]["status"], "needs-vscode")

    def test_present_tools_and_idempotent_checks(self):
        resume, rows = self.setup_rows(True)
        self.assertIsNone(resume)
        self.assertEqual((resume, rows), self.setup_rows(True))
        self.assertTrue(all(row["state"] == "ok" and row["action"] is None for row in rows.values()))
        self.assertEqual(rows["wsl"]["details"], {"windows": "10.0.26100.1", "distro": "Ubuntu", "generation": "2"})
        self.assertEqual(rows["ollama"]["details"]["gpu"], 1)

    def test_confirmed_install_skips_repeat_and_rejects_stale_plans(self):
        missing = {"id": "claude", "status": "missing", "state": "missing", "action": "install",
                   "source": setup.SOURCES["claude"], "details": {}}
        ready = dict(missing, state="ok", status="signed-in", action=None)
        with (tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"XDG_CONFIG_HOME": temp}),
              patch.object(setup, "check", side_effect=[{"steps": [row]} for row in (missing, missing, missing, ready, missing)]),
              patch.object(setup, "execute", return_value=0) as execute,
              patch.object(sys.stdin, "isatty", return_value=True),
              patch.object(sys.stderr, "isatty", return_value=True),
              redirect_stdout(StringIO()) as output, patch.object(output, "isatty", return_value=True)):
            self.assertEqual(setup.main(["install", "claude"]), 0)
            plan = json.loads(output.getvalue())
            self.assertIn("https://claude.ai/install.sh", plan["command"])
            self.assertEqual(setup.main(["install", "claude", "--confirm", plan["approval"]]), 0)
            self.assertEqual(setup.main(["install", "claude", "--confirm", plan["approval"]]), 0)
            self.assertEqual(setup.main(["install", "claude", "--confirm", "stale"]), 1)
            self.assertEqual([json.loads(line)["status"] for line in output.getvalue().splitlines()[1:3]],
                             ["completed", "already-ready"])
            execute.assert_called_once_with(plan)

    def test_wsl_confirmation_has_separate_gate(self):
        row = {"id": "wsl", "state": "missing", "status": "missing", "action": "install",
               "source": setup.SOURCES["wsl"], "details": {}}
        plan = setup.plan("install", row)
        self.assertEqual(plan["command"], "wsl --install -d Ubuntu")
        self.assertTrue(plan["admin"])
        with (patch.object(setup, "check", return_value={"steps": [row]}),
              patch.object(setup, "execute") as execute, redirect_stdout(StringIO()) as output):
            self.assertEqual(setup.main(["install", "wsl", "--confirm", plan["approval"]]), 1)
            self.assertIn("confirmation", json.loads(output.getvalue())["error"])
            output.seek(0)
            output.truncate()
            self.assertEqual(setup.main(["install", "wsl", "--confirm", plan["approval"], "--admin-restart"]), 1)
            self.assertIn("visible terminal", json.loads(output.getvalue())["error"])
            execute.assert_not_called()

    def test_model_preview_requires_space_and_uses_actual_store(self):
        row = {"id": "model", "state": "missing", "status": "missing", "action": "install",
               "source": setup.SOURCES["model"], "details": {"path": "/fixture/models", "free": 805}}
        with patch("models.manifest_size", return_value=806):
            with self.assertRaisesRegex(setup.SetupError, "free space"):
                setup.plan("install", row)
            row["details"]["free"] = 806
            plan = setup.plan("install", row)
        self.assertEqual((plan["model"], plan["size"], plan["path"]), (setup.GEMMA, 806, "/fixture/models"))

    def test_codex_requires_chatgpt_login_for_setup(self):
        with (patch.object(accounts.shutil, "which", return_value="/fixture/bin/codex"),
              patch.object(accounts, "probe", return_value=Mock(returncode=0, stdout="", stderr="Logged in using an API key"))):
            self.assertEqual(accounts.cli_status("codex", require_chatgpt=True)["state"], "needs-chatgpt")
            self.assertEqual(accounts.cli_status("codex")["state"], "signed-in")

    def test_git_preview_uses_public_noreply_and_keeps_existing_fields(self):
        with patch.object(setup, "probe", side_effect=[(0, "12345\tfixture"), (0, "Existing"), (1, "")]) as probe:
            script = setup.git_connect()
        self.assertEqual(probe.call_args_list[0].args[:5], ("gh", "api", "--hostname", "github.com", "user"))
        self.assertIn("gh auth setup-git", script)
        self.assertIn("12345+fixture@users.noreply.github.com", script)
        self.assertNotIn("user.name", script)

    def test_planned_shell_commands_parse_without_execution(self):
        with (patch.object(setup, "os_release", return_value={"ID": "ubuntu"}),
              patch.object(setup, "wsl_host", return_value=False)):
            scripts = [setup.install_script(step, {"missing": setup.BASE})
                       for step in setup.SOURCES if step not in {"wsl", "git"}]
        with patch.object(setup, "probe", side_effect=[(0, "12345\tfixture"), (1, ""), (1, "")]):
            scripts.append(setup.git_connect())
        for script in (*scripts, *setup.CONNECT.values()):
            result = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
