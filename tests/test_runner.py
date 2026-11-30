import importlib.util
import json
from datetime import datetime, timedelta, timezone
import os
import secrets
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

RUNNER = Path(__file__).resolve().parents[1] / "agents/runner.py"
SPEC = importlib.util.spec_from_file_location("runner", RUNNER)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.queue = root / "queue"
        self.repo = root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=Test", "-c",
                        "user.email=test@example.invalid", "commit", "-q", "--allow-empty",
                        "-m", "init"], check=True)
        self.env = dict(os.environ, RUNNER_HOME=str(self.queue), LOCAL_AI="on", POLL_SEC="1",
                        CLAUDE_CMD=shlex.join(["bash", "-c",
                            """echo "You've hit your 5-hour limit · resets 4:20am (Europe/Riga)" """]),
                        CODEX_CMD="bash -c 'echo Error: HTTP 429; exit 1'",
                        QWEN_CMD="bash -c 'echo ready > result'")
        (self.queue / "pending").mkdir(parents=True)

    def cli(self, *args):
        return subprocess.run([sys.executable, RUNNER, *args], env=self.env,
                              capture_output=True, text=True, timeout=15)

    def enqueue(self, extra=""):
        (self.queue / "pending/example.md").write_text(
            f"REPO={self.repo}\nOUTPUT=result\n{extra}\nWork\n")

    def launcher(self, *args, data=None, env=None):
        return subprocess.run(["bash", RUNNER.with_name("az-agents.sh"), *args],
                              env=env or self.env, input=json.dumps(data) if data is not None else None,
                              capture_output=True, text=True, timeout=15)

    def test_launcher_schedule_ticks_in_runner_and_deduplicates(self):
        from schedule import cron_next, release_due

        (self.queue / "state").mkdir()
        draft = {"folder": str(self.repo), "prompt": "Test scheduled work", "goal": "Record completion."}
        due = datetime.now(timezone.utc) + timedelta(seconds=2)
        result = self.launcher("schedule", "add", "--json", data=draft | {"at": due.isoformat()})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entry = json.loads(result.stdout)
        self.assertEqual(self.cli("--once", "--task", "nothing").returncode, 0)
        self.assertFalse(list((self.queue / "pending").glob("*.md")))
        time.sleep(max(0, (due - datetime.now(timezone.utc)).total_seconds()) + 0.05)
        for _ in range(2):
            self.assertEqual(self.cli("--once", "--task", "nothing").returncode, 0)
        queued, = (self.queue / "pending").glob("*.md")
        self.assertIn(entry["id"], queued.stem)
        self.assertIn(f"OUTPUT=.az/results/{queued.stem}.md", queued.read_text())
        result = self.launcher("schedule", "add", data=draft | {"cron": "*/5 * * * *"})
        recurring = json.loads(result.stdout)
        first = datetime.fromisoformat(recurring["next_at"])
        self.assertEqual(first.minute % 5, 0)
        after = first + timedelta(minutes=17)
        self.assertEqual(len(release_due(self.queue, after)), 1)
        self.assertEqual(release_due(self.queue, after), [])
        self.assertEqual(cron_next("0 9 29 2 *", datetime(2026, 3, 1, tzinfo=timezone.utc)),
                         datetime(2028, 2, 29, 9, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            cron_next("0 9 30 2 *", first)
        listing = json.loads(self.launcher("schedule", "list").stdout)["entries"]
        self.assertNotIn("text", listing[0])
        self.assertEqual(listing[0]["status"], "queued")
        self.assertGreater(datetime.fromisoformat(listing[1]["next_at"]), after)
        self.assertTrue(json.loads(self.launcher("schedule", "remove", data={"id": entry["id"]}).stdout)["removed"])
        self.assertTrue(queued.is_file())

    def test_launcher_mcp_tools_and_decision_release(self):
        (self.queue / "state").mkdir()
        self.enqueue("AGENT=codex\n")
        self.env["RUNNER_HOMES"] = str(self.queue)
        self.env["HOME"] = str(self.repo.parent)
        self.env["XDG_STATE_HOME"] = str(self.repo.parent / "state")
        self.env["CODEX_CMD"] = "bash -c 'printf ok > result'"
        secret = secrets.token_urlsafe(32)
        self.env["XDG_CONFIG_HOME"] = str(self.repo.parent / "config")
        token_path = Path(self.env["XDG_CONFIG_HOME"]) / "az-agents/ui-token"
        token_path.parent.mkdir(parents=True)
        token_path.write_text(secret)
        document = self.repo / "DECISIONS.md"
        document.write_text("## D-071 Work\n- Task: example\n"
                            f"- Question: Choice for {secret}?\n- Option: A\n- Option: B\n"
                            "- Recommendation: B\n\n## Unrelated\nKeep this.\n")
        self.assertEqual(self.cli("--once").returncode, 3)
        self.assertTrue((self.queue / "state/example.hold").exists())
        process = subprocess.Popen(["bash", RUNNER.with_name("az-agents.sh"), "mcp"],
                                   env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        def close():
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

        self.addCleanup(close)
        sequence = 0

        def rpc(method, params=None, notification=False):
            nonlocal sequence
            sequence += 1
            request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notification:
                request["id"] = sequence
            process.stdin.write(json.dumps(request) + "\n")
            process.stdin.flush()
            if not notification:
                wire = process.stdout.readline()
                self.assertNotIn(secret, wire)
                response = json.loads(wire)
                self.assertEqual(response["id"], sequence)
                return response

        def call(tool, **arguments):
            return rpc("tools/call", {"name": tool, "arguments": arguments})["result"]

        self.assertEqual(rpc("initialize", {"protocolVersion": "2025-11-25"})["result"]["protocolVersion"], "2025-11-25")
        rpc("notifications/initialized", notification=True)
        expected = ("status task_add task_list task_show task_cancel schedule_add schedule_list schedule_remove "
                    "decisions_list decisions_answer models_list models_pull models_remove services_start "
                    "services_stop profiles_list profiles_switch doctor_run")
        tools = rpc("tools/list")["result"]["tools"]
        self.assertEqual({tool["name"] for tool in tools}, set(expected.split()))
        self.assertFalse(call("status")["isError"])
        self.assertTrue(call("task_show", task="example")["structuredContent"]["held"])
        self.assertTrue(call("task_cancel", task="example", confirm=False)["isError"])
        self.assertTrue(call("models_remove", name="fixture", confirm="true")["isError"])
        row, = call("decisions_list")["structuredContent"]["decisions"]
        self.assertIn("[secret]", row["question"])
        self.assertEqual(row["options"], ["A", "B"])
        answer = {"task": "example", "id": row["id"], "revision": row["revision"], "option": 2}
        self.assertTrue(call("decisions_answer", **answer)["isError"])
        self.assertTrue(call("decisions_answer", **(answer | {"revision": "stale"}), confirm=True)["isError"])
        self.assertFalse(call("decisions_answer", **answer, confirm=True)["isError"])
        self.assertFalse((self.queue / "state/example.hold").exists())
        self.assertIn("- Answer: 2\n\n## Unrelated\nKeep this.", document.read_text())
        self.assertFalse(call("decisions_answer", **answer, confirm=True)["isError"])
        self.assertEqual(call("decisions_list")["structuredContent"]["decisions"], [])
        result = self.cli("--once")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.queue / "done/example.md").is_file())
        queued = call("task_add", folder=str(self.repo), title="Local docs", prompt=secret,
                      goal="Report updates.")["structuredContent"]["task"]
        self.assertEqual(call("task_show", task=queued)["structuredContent"]["title"], "Local docs")
        self.assertFalse(call("task_cancel", task=queued, confirm=True)["isError"])
        self.assertTrue((self.queue / "removed" / (queued + ".md")).is_file())

    def test_mcp_client_install_backs_up_and_preserves_config(self):
        home = self.repo.parent / "client-home"
        codex = home / "codex"
        codex.mkdir(parents=True)
        claude_config = home / ".claude.json"
        codex_config = codex / "config.toml"
        old_claude = '{"unrelated":true}\n'
        old_codex = '# existing config\nmodel = "example"\n'
        claude_config.write_text(old_claude)
        codex_config.write_text(old_codex)
        env = self.env | {"HOME": str(home), "CODEX_HOME": str(codex), "XDG_STATE_HOME": str(home / "state")}
        result = self.launcher("mcp", "install", "--target", "all", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        clients = json.loads(result.stdout)["clients"]
        for name, previous in (("claude", old_claude), ("codex", old_codex)):
            backup = Path(clients[name]["backup"])
            self.assertEqual(backup.read_text(), previous)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertTrue(json.loads(claude_config.read_text())["unrelated"])
        self.assertIn("az-ai-center", json.loads(claude_config.read_text())["mcpServers"])
        self.assertIn(old_codex.rstrip(), codex_config.read_text())
        self.assertIn("[mcp_servers.az-ai-center]", codex_config.read_text())
        again = self.launcher("mcp", "install", "--target", "all", env=env)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertTrue(all(not client["changed"] for client in json.loads(again.stdout)["clients"].values()))
        conflict = '[mcp_servers.az-ai-center]\ncommand = "other"\n'
        claude_config.write_text(old_claude)
        codex_config.write_text(conflict)
        self.assertNotEqual(self.launcher("mcp", "install", "--target", "all", env=env).returncode, 0)
        self.assertEqual(claude_config.read_text(), old_claude)
        self.assertEqual(codex_config.read_text(), conflict)

    def test_real_limit_reset_timezone_even_on_zero_exit(self):
        zone = ZoneInfo("Europe/Riga")
        now = int(datetime(2026, 11, 29, 3, tzinfo=zone).timestamp())
        kind, when = runner.classify(
            ["You've hit your 5-hour limit · resets 4:20am (Europe/Riga)"], 0, now)
        self.assertEqual(kind, "quota")
        self.assertEqual(datetime.fromtimestamp(when, zone).strftime("%H:%M:%S"), "04:20:10")
        self.assertEqual(runner.classify(["API Error: 429"], 1, now)[0], "quota")
        self.assertEqual(runner.classify(["Error: HTTP 401"], 1, now)[0], "auth")
        self.assertEqual(runner.classify(["connection refused"], 1, now)[0], "network")
        self.assertEqual(runner.classify(["tests failed"], 1, now)[0], "execution")

    def test_fallback_and_recovery_across_processes(self):
        self.enqueue("LOCAL_OK=yes\n")
        self.env["LOCAL_AI"] = "off"
        self.assertEqual(self.cli("--once").returncode, 3)
        self.assertFalse((self.repo / "result").exists())
        self.assertTrue((self.queue / "state/claude.blocked").exists())
        self.assertTrue((self.queue / "state/codex.blocked").exists())
        self.env["LOCAL_AI"] = "on"
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertTrue((self.queue / "done/example.md").exists())
        self.assertIn("DONE: qwen", (self.repo / ".az/example.ledger.md").read_text())
        (self.queue / "done/example.md").unlink()
        (self.queue / "state/claude.blocked").write_text("0")
        self.env["CLAUDE_CMD"] = "bash -c 'echo recovered > result'"
        self.enqueue("VERIFY=grep recovered result\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertEqual((self.repo / "result").read_text().strip(), "recovered")

    def test_critical_task_never_falls_back_to_qwen(self):
        self.enqueue()
        self.assertEqual(self.cli("--once").returncode, 3)
        self.assertFalse((self.repo / "result").exists())
        self.assertFalse(list((self.queue / "logs").glob("*.qwen.*.log")))

    def test_interrupted_task_accepts_output_only_after_reverification(self):
        self.enqueue("AGENT=qwen\nVERIFY=grep -qx ready result\n")
        self.env["LOCAL_AI"] = "off"
        state = self.queue / "state"
        state.mkdir()
        (state / "example.attempts").write_text("1")
        (self.repo / "result").write_text("ready\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertIn("recovered verified output", (self.repo / ".az/example.ledger.md").read_text())

    def test_held_task_does_not_block_an_independent_task(self):
        self.enqueue("AGENT=claude\n")
        (self.queue / "state").mkdir()
        (self.queue / "state/example.hold").touch()
        (self.queue / "pending/next.md").write_text(
            f"REPO={self.repo}\nORDER=qwen,codex\nLOCAL_OK=yes\nOUTPUT=result\n\nWork\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertTrue((self.queue / "pending/example.md").is_file())
        self.assertTrue((self.queue / "done/next.md").is_file())
        self.assertIn("DONE: qwen", (self.repo / ".az/next.ledger.md").read_text())

    def test_task_dependency_is_respected(self):
        self.enqueue("AGENT=qwen\nREQUIRES=setup\n")
        self.assertEqual(self.cli("--once").returncode, 3)
        (self.queue / "done/setup.md").touch()
        self.assertEqual(self.cli("--once").returncode, 0)

    def test_remote_allowance_is_explicit_and_requires_full_rights(self):
        self.env["CODEX_CMD"] = shlex.join(["bash", "-c", 'printf %s "$0" > result'])
        self.enqueue("AGENT=codex\nREMOTE=private\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        prompt = (self.repo / "result").read_text()
        self.assertIn("Do not push", prompt)
        self.assertIn(str(self.repo / "result"), prompt)

    def test_full_rights_remote_allowance_is_limited_to_the_named_private_task(self):
        self.env["CODEX_CMD"] = shlex.join(["bash", "-c", 'printf %s "$0" > result'])
        self.enqueue("AGENT=codex\nREMOTE=private\n")
        self.assertEqual(self.cli("--once", "--full").returncode, 0)
        prompt = (self.repo / "result").read_text()
        self.assertIn("explicitly named private repositories", prompt)
        self.assertIn("Never change visibility or permissions", prompt)

    def test_approved_publication_needs_full_rights_and_keeps_existing_repos_safe(self):
        self.env["CODEX_CMD"] = shlex.join(["bash", "-c", 'printf %s "$0" > result'])
        self.enqueue("AGENT=codex\nREMOTE=approved\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertIn("Do not push", (self.repo / "result").read_text())

    def test_approved_publication_with_full_rights_names_only_owner_approved_operations(self):
        self.env["CODEX_CMD"] = shlex.join(["bash", "-c", 'printf %s "$0" > result'])
        self.enqueue("AGENT=codex\nREMOTE=approved\n")
        self.assertEqual(self.cli("--once", "--full").returncode, 0)
        prompt = (self.repo / "result").read_text()
        self.assertIn("owner-approved remote operations", prompt)
        self.assertIn("of existing repositories", prompt)
        self.assertNotIn("Do not push", prompt)

    def test_out_of_credits_is_treated_as_quota(self):
        self.assertTrue(runner.LIMIT.search("ERROR: Your workspace is out of credits. Add credits to continue."))

    def test_claude_turns_and_model_come_from_task_headers(self):
        argv = runner.command("claude", True, {"MAX_TURNS": "150", "CLAUDE_MODEL": "sonnet"})
        self.assertEqual(argv[argv.index("--max-turns") + 1], "150")
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertIn("--dangerously-skip-permissions", argv)
        default = runner.command("claude", False, {})
        self.assertGreaterEqual(int(default[default.index("--max-turns") + 1]), 100)
        with self.assertRaises(ValueError):
            runner.command("claude", True, {"MAX_TURNS": "many"})
        self.assertEqual(runner.command("codex", True, {"CODEX_MODEL": "gpt-x"})[2:4], ["-m", "gpt-x"])

    def test_missing_counter_resumes_after_existing_logs(self):
        self.enqueue("AGENT=codex\n")
        self.env["CODEX_CMD"] = "bash -c 'echo ready > result'"
        logs = self.queue / "logs"
        logs.mkdir()
        prior = logs / "example.codex.1.log"
        prior.write_text("previous run\n")
        (logs / "example.7.verify.log").write_text("previous verifier\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertEqual(prior.read_text(), "previous run\n")
        self.assertTrue((logs / "example.codex.8.log").is_file())

    def test_log_collision_keeps_task_pending(self):
        self.enqueue("AGENT=codex\n")
        logs = self.queue / "logs"
        logs.mkdir()
        # Pin the next log name so it collides even with log-based numbering.
        original = runner.last_attempt
        self.addCleanup(setattr, runner, "last_attempt", original)
        runner.last_attempt = lambda name, counter: 0
        # Run in-process: make the agent command available without a real codex binary.
        environment = mock.patch.dict(os.environ, {"CODEX_CMD": "bash -c true"})
        environment.start()
        self.addCleanup(environment.stop)
        (logs / "example.codex.1.log").write_text("earlier\n")
        runner.ROOT, runner.STATE, runner.LOGS = self.queue, self.queue / "state", logs
        (self.queue / "state").mkdir()
        with self.assertRaises(FileExistsError):
            runner.task_attempt(self.queue / "pending/example.md", False, 0)
        self.assertEqual((logs / "example.codex.1.log").read_text(), "earlier\n")
        # The queue loop must keep the task pending instead of moving it to failed/.
        argv = sys.argv
        self.addCleanup(setattr, sys, "argv", argv)
        sys.argv = ["runner", "--once"]
        self.assertEqual(runner.main(), 3)
        self.assertTrue((self.queue / "pending/example.md").is_file())
        self.assertFalse((self.queue / "failed/example.md").exists())
        self.assertIn("log collision", (logs / "runner.log").read_text())

    def test_cloud_task_ignores_local_context_when_disabled(self):
        self.env.update(LOCAL_AI="off", CODEX_CMD="bash -c 'echo ready > result'")
        self.enqueue("AGENT=codex\nLOCAL_CONTEXT=yes\nPUBLIC_TOPIC=python\nDOCS=missing.md\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertFalse((self.queue / "state/context").exists())

    def test_development_prefers_codex_without_explicit_order(self):
        self.enqueue("CATEGORY=development\n")
        self.env.update(CODEX_CMD="bash -c 'echo ready > result'", AGENT_ORDER="")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertIn("DONE: codex", (self.repo / ".az/example.ledger.md").read_text())
        self.assertFalse((self.queue / "state/claude.blocked").exists())

    def test_reviewed_script_runs_without_a_model(self):
        script = self.repo / "smoke.sh"
        script.write_text("#!/bin/sh\nprintf 'ready\\n' > result\n")
        script.chmod(0o700)
        self.enqueue("AGENT=script\nSCRIPT=smoke.sh\nVERIFY=grep -qx ready result\n")
        self.assertEqual(self.cli("--once").returncode, 0)
        self.assertTrue((self.queue / "done/example.md").is_file())

    def test_configured_api_key_is_scoped_to_adapter_and_absent_from_runner_logs(self):
        root = self.queue.parent
        home = root / "home"
        self.env.update(HOME=str(home), XDG_CONFIG_HOME=str(root / "config"))
        registry = Path(self.env["XDG_CONFIG_HOME"]) / "az-agents/executors.json"
        registry.parent.mkdir(parents=True)
        adapter = self.repo / "adapter.sh"
        adapter.write_text(
            '#!/bin/sh\n'
            'test -n "$FIXTURE_API_KEY" || exit 2\n'
            'case "$*" in *"$FIXTURE_API_KEY"*) exit 3 ;; esac\n'
            'printf "%s\\n" "$FIXTURE_API_KEY" >&2\n'
            'echo ready > result\n')
        adapter.chmod(0o700)
        registry.write_text(json.dumps({"executors": {"fixture": {
            "backend": "command", "roles": ["tests"], "enabled": True,
            "argv": [str(adapter)], "api_key_env": "FIXTURE_API_KEY",
        }}}))
        self.enqueue("ROLE=tests\nEXECUTOR=fixture\nEXECUTOR_LIST_ONLY=yes\n"
                     'VERIFY=test -z "$FIXTURE_API_KEY" && grep -qx ready result\n')
        self.assertEqual(self.cli("--once").returncode, 3)
        key = secrets.token_urlsafe(32)
        saved = subprocess.run([sys.executable, RUNNER.with_name("accounts.py"), "save-key"], env=self.env,
                               input=json.dumps({"provider": "fixture", "key": key}),
                               capture_output=True, text=True, timeout=5)
        self.assertEqual(saved.returncode, 0)
        result = self.cli("--once")
        self.assertEqual(result.returncode, 0)
        self.assertTrue(key not in result.stdout and key not in result.stderr)
        self.assertTrue((self.queue / "done/example.md").is_file())
        attempt = self.queue / "logs/example.fixture.1.log"
        self.assertIn("[REDACTED]", attempt.read_text())
        for log_path in (self.queue / "logs").iterdir():
            self.assertTrue(key.encode() not in log_path.read_bytes(), log_path.name)

    def test_pause_and_verification_gate(self):
        self.enqueue("AGENT=claude\nVERIFY=false\n")
        self.env.update(CLAUDE_CMD="bash -c 'echo ready > result'", MAX_ATTEMPTS="1")
        self.assertEqual(self.cli("pause").returncode, 0)
        self.assertEqual(self.cli("--once").returncode, 3)
        self.assertEqual(self.cli("resume").returncode, 0)
        self.assertEqual(self.cli("--once").returncode, 4)
        self.assertTrue((self.queue / "failed/example.md").exists())


if __name__ == "__main__":
    unittest.main()
