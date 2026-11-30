"""Runner pipelines: plan from a request, queue state, executors, handoff, scenarios."""
import json
import os
import secrets
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "agents"
RUNNER = AGENTS / "runner.py"
CLI = AGENTS / "pipelines.py"
sys.path.insert(0, str(AGENTS))

import executors  # noqa: E402
import handoff  # noqa: E402
import miniyaml  # noqa: E402
import planner  # noqa: E402
import queue_state  # noqa: E402
import runner_window  # noqa: E402

STUB = r'''
import os, re, sys
name, prompt = sys.argv[1], sys.argv[-1]
with open(os.environ["STUB_CALLS"], "a") as calls:
    print(name, file=calls)
with open(os.environ["STUB_CALLS"] + ".prompts", "a") as prompts:
    print(prompt.replace("\n", " "), file=prompts)
mode = os.environ.get("STUB_" + name.upper(), "ok")
if mode == "quota":
    print("You've hit your usage limit")
    sys.exit(1)
if mode == "fail":
    print("tests failed")
    sys.exit(1)
if mode == "sleep":
    import time; time.sleep(30)
match = re.search(r"Write the required task result to (\S+?\.md)\. ", prompt)
if match:
    with open(match.group(1), "w") as out:
        print(f"result by {name}", file=out)
'''

PLAN_STUB = r'''
import json, os, sys
mode = os.environ.get("PLAN_MODE", "ok")
if mode == "quota":
    print("Error: HTTP 429")
    sys.exit(1)
plan = {"title": "Login form", "tasks": [
    {"id": "tests", "title": "Tests", "prompt": "Test the form", "priority": 2, "role": "tests",
     "depends_on": ["code"], "acceptance": ["Tests pass"]},
    {"id": "code", "title": "Code", "prompt": "Build the form", "priority": 1, "role": "coding",
     "depends_on": ["design"], "acceptance": ["Form works"], "critical": True,
     "subtasks": [{"id": "html", "title": "Markup", "prompt": "Write markup", "acceptance": ["Markup"]},
                  {"id": "js", "title": "Script", "prompt": "Write script", "acceptance": ["Script"]}]},
    {"id": "design", "title": "Design", "prompt": "Analyse", "role": "analysis",
     "acceptance": ["Plan written"]}]}
if mode == "cycle":
    plan["tasks"][2]["depends_on"] = ["tests"]
print("Here is the plan:\n```json\n" + json.dumps(plan) + "\n```")
'''


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.queue = self.tmp / "queue"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git = ["git", "-C", str(self.repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "app.txt").write_text("v1\n")
        subprocess.run([*git, "add", "app.txt"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
        stub = self.tmp / "stub.py"
        stub.write_text(STUB)
        plan_stub = self.tmp / "plan_stub.py"
        plan_stub.write_text(PLAN_STUB)
        self.calls = self.tmp / "calls.txt"
        config = self.tmp / "config"
        (config / "az-agents").mkdir(parents=True)
        self.env = dict(os.environ, RUNNER_HOME=str(self.queue), XDG_CONFIG_HOME=str(config),
                        LOCAL_AI="on", POLL_SEC="1", STUB_CALLS=str(self.calls),
                        CLAUDE_CMD=f"{sys.executable} {stub} claude",
                        CODEX_CMD=f"{sys.executable} {stub} codex",
                        QWEN_CMD=f"{sys.executable} {stub} qwen",
                        AZ_PLAN_CMD=f"{sys.executable} {plan_stub}")
        for key in ("AGENT_ORDER", "AUTO_SWITCH", "CLAUDE_ENABLED", "CODEX_ENABLED", "ALLOW_PAID"):
            self.env.pop(key, None)
        (self.queue / "pending").mkdir(parents=True)
        self.old_env = {key: os.environ.get(key) for key in ("XDG_CONFIG_HOME", "LOCAL_AI")}
        os.environ["XDG_CONFIG_HOME"] = str(config)
        os.environ["LOCAL_AI"] = "on"
        self.addCleanup(self.restore)

    def restore(self):
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def cli(self, *args, input_text=None):
        return subprocess.run([sys.executable, str(CLI), *args], env=self.env, capture_output=True,
                              text=True, timeout=30, input=input_text)

    def runner(self, *args):
        return subprocess.run([sys.executable, str(RUNNER), "--once", *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def state(self, name):
        return queue_state.get(self.queue, name) or {}

    def enqueue(self, name, extra=""):
        (self.queue / "pending" / f"{name}.md").write_text(
            f"REPO={self.repo}\nOUTPUT=.az/results/{name}.md\nROLE=coding\n"
            + (extra.strip() + "\n" if extra.strip() else "") + "\nDo the work\n")

    def prompt_seen(self, name):
        path = Path(str(self.calls) + ".prompts")
        return path.read_text() if path.exists() else ""

    def called(self):
        return self.calls.read_text().split() if self.calls.exists() else []


class RunnerWindowTests(Base):
    def test_wizard_renders_and_enqueues_the_reviewed_bytes(self):
        self.enqueue("dependency")
        data = {"id": "task-fixture", "folder": str(self.repo), "title": "Review docs",
                "prompt": "Review the README", "goal": "Record findings", "requires": ["dependency"],
                "agents": ["codex", "claude"], "executor_role": "coding", "formats": ["lv", "checks"],
                "verify": "git diff --check", "permissions": "safe"}
        with patch.object(runner_window, "ROOT", self.queue):
            draft = runner_window.task_preview(data)
            self.assertFalse((self.queue / "pending/task-fixture.md").exists())
            with self.assertRaisesRegex(ValueError, "Preview it again"):
                runner_window.add_task(data | {"digest": draft["digest"], "verify": "git status"})
            payload = data | {"digest": draft["digest"]}
            self.assertEqual(runner_window.add_task(payload), {"task": "task-fixture", "folder": "pending"})
            self.assertEqual(runner_window.add_task(payload), {"task": "task-fixture", "folder": "pending"})
        text = (self.queue / "pending/task-fixture.md").read_text()
        self.assertEqual(text, draft["text"])
        for expected in ("REMOTE=local", "EXECUTOR=codex", "FALLBACK=claude", "EXECUTOR_LIST_ONLY=yes",
                         "REQUIRES=dependency", "Write in Latvian."):
            self.assertIn(expected, text)

    def test_wizard_rejects_invalid_dependencies_and_format_combinations(self):
        data = {"id": "task-fixture", "folder": str(self.repo), "prompt": "Work", "goal": "Done"}
        with patch.object(runner_window, "ROOT", self.queue):
            with self.assertRaisesRegex(ValueError, "dependency"):
                runner_window.task_preview(data | {"requires": ["missing"]})
            with self.assertRaisesRegex(ValueError, "one response"):
                runner_window.task_preview(data | {"formats": ["en", "ru"]})
            with self.assertRaisesRegex(ValueError, "Invalid verify"):
                runner_window.task_preview(data | {"verify": "true\nREMOTE=approved"})

    def test_statistics_use_observed_events_and_keep_failed_retries(self):
        from datetime import datetime, timedelta
        start = datetime.now().astimezone().replace(microsecond=0)
        logs = self.queue / "logs"
        logs.mkdir()
        events = [
            (0, {"kind": "completed", "task": "task-one", "outcome": "failed"}),
            (0, {"kind": "limit", "agent": "claude", "retry_at": start.isoformat(), "seconds": 30}),
            (42, {"kind": "available", "agent": "claude"}),
            (42, {"kind": "attempt", "task": "task-one", "agent": "claude", "seconds": 4}),
            (42, {"kind": "completed", "task": "task-one", "outcome": "done"}),
            (42, {"kind": "cost", "agent": "configured", "currency": "USD", "amount": "0.002"}),
            (42, {"kind": "cost", "agent": "configured", "currency": "USD", "amount": "0.003"}),
        ]
        (logs / "runner.log").write_text("".join(
            f"[{(start + timedelta(seconds=seconds)).isoformat()}] AZ_EVENT {json.dumps(event)}\n"
            for seconds, event in events))
        with patch.object(runner_window, "ROOT", self.queue):
            data = runner_window.statistics()
        self.assertEqual(sum(day["done"] for day in data["days"]), 1)
        self.assertEqual(sum(day["failed"] for day in data["days"]), 1)
        self.assertEqual(data["task_seconds"], {"task-one": 4})
        self.assertEqual(data["limits"][0]["waited_seconds"], 42)
        self.assertEqual(data["costs"], [{"agent": "configured", "currency": "USD", "amount": "0.005"}])


class PlanTests(Base):
    def test_plan_from_request_needs_confirmation_then_queues_in_order(self):
        result = self.cli("plan", "--text", "Add a login form", "--repo", str(self.repo), "--prefix", "lf")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("plan confirm", result.stdout)
        self.assertEqual(list((self.queue / "pending").glob("*.md")), [])
        ident = sorted((self.queue / "plans").glob("*.json"))[0].stem
        self.assertIn(ident, self.cli("plan", "list").stdout)
        document = planner.load_plan(self.queue, ident)
        names = [planner.task_name(document, task) for task in document["tasks"]]
        self.assertEqual(names, ["lf-design", "lf-code--html", "lf-code--js", "lf-code", "lf-tests"])
        self.assertIn("КРИТИЧНО", result.stdout)
        result = self.cli("plan", "confirm", ident)
        self.assertEqual(result.returncode, 0, result.stderr)
        pending = {path.stem for path in (self.queue / "pending").glob("*.md")}
        self.assertEqual(pending, set(names))
        code = (self.queue / "pending/lf-code.md").read_text()
        self.assertIn("REQUIRES=lf-design lf-code--html lf-code--js", code)
        self.assertIn("CRITICAL=yes", code)
        self.assertIn("ROLE=coding", code)
        self.assertIn("REQUIRES=lf-design", (self.queue / "pending/lf-code--html.md").read_text())
        self.assertIn("REQUIRES=lf-code--html", (self.queue / "pending/lf-code--js.md").read_text())
        self.assertIn("LOCAL_OK=yes", (self.queue / "pending/lf-tests.md").read_text())
        self.assertEqual(queue_state.load(self.queue)["order"], names)
        self.assertEqual(self.state("lf-code")["priority"], 1)
        self.assertEqual(self.cli("plan", "confirm", ident).returncode, 1)

    def test_planner_falls_back_to_second_model_on_quota(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, mode in (("claude", "quota"), ("codex", "ok")):
            script = bin_dir / name
            script.write_text(f"#!/bin/sh\nPLAN_MODE={mode} exec {sys.executable} {self.tmp / 'plan_stub.py'}\n")
            script.chmod(0o755)
        self.env.pop("AZ_PLAN_CMD")
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"
        result = self.cli("plan", "--text", "Login", "--repo", str(self.repo), "--prefix", "fb", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Источник: codex", result.stdout)
        self.assertIn("== claude rc=1", (self.queue / "logs/planner.log").read_text())

    def test_cycles_and_bad_plans_are_rejected(self):
        self.env["PLAN_MODE"] = "cycle"
        result = self.cli("plan", "--text", "x", "--repo", str(self.repo), "--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("dependency cycle", result.stderr)
        self.assertEqual(list((self.queue / "pending").glob("*.md")), [])
        base = {"title": "t", "prompt": "p", "acceptance": ["a"]}
        for tasks, message in (
                ([{**base, "id": "a", "depends_on": ["a"]}], "depends on itself"),
                ([{**base, "id": "a", "depends_on": ["zz"]}], "unknown dependency"),
                ([{**base, "id": "a"}, {**base, "id": "a"}], "duplicate"),
                ([{**base, "id": "a", "role": "magic"}], "role"),
                ([{**base, "id": "a", "acceptance": []}], "acceptance"),
                ([{**base, "id": "a", "role": "coding", "executor": "qwen"}], "audit/tests"),
                ([{**base, "id": "a", "role": "audit", "executor": "qwen", "critical": True}], "weak")):
            with self.subTest(message=message), self.assertRaisesRegex(planner.PlanError, message):
                planner.normalise({"tasks": tasks})
        planner.normalise({"tasks": [{**base, "id": "a", "role": "audit", "executor": "qwen",
                                      "critical": True}]}, allow_weak=True)

    def test_list_without_model_and_queue_editing(self):
        request = self.tmp / "list.md"
        request.write_text("1. First thing\n2. Second thing\n3. Third thing\n")
        result = self.cli("plan", "--file", str(request), "--repo", str(self.repo), "--no-model",
                          "--prefix", "l", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli("queue", "move", "l-third-thing", "--first").returncode, 0)
        self.assertEqual(self.cli("queue", "priority", "l-second-thing", "1").returncode, 0)
        rows = json.loads(self.cli("queue", "list", "--json").stdout)
        self.assertEqual([row["task"] for row in rows], ["l-second-thing", "l-third-thing", "l-first-thing"])
        bad = self.cli("queue", "edit", "l-first-thing", "--set", "REQUIRES=l-second-thing")
        self.assertEqual(bad.returncode, 0, bad.stderr)
        cycle = self.cli("queue", "edit", "l-second-thing", "--set", "REQUIRES=l-first-thing")
        self.assertEqual(cycle.returncode, 1)
        self.assertIn("cycle", cycle.stderr)
        self.assertEqual(self.cli("queue", "edit", "l-first-thing", "--set", "ROLE=magic").returncode, 1)
        self.assertEqual(self.cli("queue", "remove", "l-second-thing").returncode, 1)  # has a dependent
        self.assertEqual(self.cli("queue", "remove", "l-third-thing").returncode, 0)
        self.assertTrue((self.queue / "removed/l-third-thing.md").is_file())
        self.assertEqual(self.cli("queue", "pause", "l-second-thing").returncode, 0)
        self.assertEqual(self.runner("--task", "l-second-thing").returncode, 3)
        self.assertEqual(self.state("l-second-thing")["status"], "paused")
        self.assertEqual(self.cli("queue", "resume", "l-second-thing").returncode, 0)
        self.assertEqual(self.runner("--task", "l-second-thing").returncode, 0)
        self.assertEqual(self.state("l-second-thing")["status"], "done")


class StateAndHandoffTests(Base):
    def test_state_tracks_waiting_running_done_and_failed(self):
        self.enqueue("a-first")
        self.enqueue("b-second", "REQUIRES=a-first")
        self.assertEqual(self.runner("--task", "b-second").returncode, 3)
        self.assertEqual(self.state("b-second")["status"], "waiting")
        self.assertIn("a-first", self.state("b-second")["next_step"])
        self.assertEqual(self.runner().returncode, 0)
        first = self.state("a-first")
        self.assertEqual((first["status"], first["executor"], first["attempt"]), ("done", "claude", 1))
        self.assertTrue(first["started_at"] and first["finished_at"])
        self.env["STUB_CLAUDE"] = self.env["STUB_CODEX"] = "fail"
        self.env.update(MAX_ATTEMPTS="1", POLL_SEC="60")
        self.assertEqual(self.runner().returncode, 3)
        self.assertEqual(self.state("b-second")["status"], "waiting")
        self.assertEqual(self.state("b-second")["last_result"], "execution")
        (self.queue / "state/b-second.claude.retry").write_text("0")
        self.assertEqual(self.runner().returncode, 4)
        self.assertEqual(self.state("b-second")["status"], "failed")
        raw = json.loads((self.queue / "state/queue-state.json").read_text())
        self.assertEqual(set(raw), {"version", "updated_at", "order", "tasks"})

    def test_manual_handoff_keeps_journal_and_reverse_switch(self):
        self.enqueue("work")
        az = self.repo / ".az"
        az.mkdir()
        (az / "work.ledger.md").write_text("- DONE 1: analysed the form\n- note without status\n")
        (self.repo / "app.txt").write_text("v2\n")
        result = self.cli("handoff", "work", "--to", "codex", "--next", "Finish the validation")
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = (az / "work.handoff.md").read_text()
        for expected in ("DONE 1: analysed the form", "M app.txt", "app.txt | 2", "Finish the validation",
                         "To: codex"):
            self.assertIn(expected, snapshot)
        self.assertNotIn("note without status", snapshot.split("## DONE")[1].split("##")[0])
        self.assertIn("HANDOFF:", (az / "HANDOFF.md").read_text())
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["codex"])
        ledger = (az / "work.ledger.md").read_text()
        self.assertIn("DONE 1: analysed the form", ledger)
        self.assertIn("HANDOFF: none -> codex", ledger)
        self.assertIn("DONE: codex", ledger)
        self.assertEqual(self.state("work")["executor"], "codex")
        # Reverse switch works the same way.
        self.enqueue("back")
        self.assertEqual(self.cli("handoff", "back", "--to", "codex").returncode, 0)
        self.assertEqual(self.cli("handoff", "back", "--to", "claude").returncode, 0)
        self.assertEqual(handoff.forced(self.queue, "back"), "claude")
        self.assertEqual(self.cli("handoff", "back", "--to", "qwen").returncode, 1)  # local, coding role

    def test_one_executor_per_task(self):
        self.enqueue("busy")
        with handoff.task_lock(self.queue, "busy"):
            result = self.cli("handoff", "busy", "--to", "codex")
            self.assertEqual(result.returncode, 1)
            self.assertIn("one executor per task", result.stderr)
            self.assertEqual(self.runner().returncode, 3)
            self.assertEqual(self.called(), [])
            with self.assertRaises(handoff.TaskBusy):
                with handoff.task_lock(self.queue, "busy"):
                    pass
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude"])

    def test_automatic_handoff_on_quota_saves_snapshot(self):
        self.enqueue("auto")
        (self.repo / ".az").mkdir()
        (self.repo / ".az/auto.ledger.md").write_text("- DONE 1: first step\n")
        self.env["STUB_CLAUDE"] = "quota"
        # One runner pass: Claude hits its limit, the snapshot is written, Codex continues.
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude", "codex"])
        self.assertEqual(handoff.forced(self.queue, "auto"), "codex")
        snapshot = (self.repo / ".az/auto.handoff.md").read_text()
        self.assertIn("automatic: quota", snapshot)
        self.assertIn("From: claude → To: codex", snapshot)
        self.assertIn("DONE 1: first step", snapshot)
        self.assertTrue((self.queue / "logs/auto.codex.2.log").is_file())
        self.assertIn("A previous executor handed this task over",
                      (self.queue / "logs/auto.codex.2.log").read_text() + self.prompt_seen("auto"))
        state = self.state("auto")
        self.assertEqual((state["status"], state["executor"], state["attempt"]), ("done", "codex", 2))

    def test_assigned_executor_waits_unless_rules_allow_switch(self):
        self.enqueue("strict", "HANDOFF_ON=failures:2")
        self.enqueue("relaxed")
        for name in ("strict", "relaxed"):
            handoff.assign(self.queue, name, "claude")
        (self.queue / "state/claude.blocked").write_text(str(int(time.time()) + 600))
        (self.queue / "state/claude.reason").write_text("quota")
        self.assertEqual(self.runner("--task", "strict").returncode, 3)
        self.assertEqual(self.called(), [])
        self.assertEqual(handoff.forced(self.queue, "strict"), "claude")
        self.assertEqual(self.runner("--task", "relaxed").returncode, 0)
        self.assertEqual(self.called(), ["codex"])
        self.assertIn("automatic: quota reported for claude",
                      (self.repo / ".az/relaxed.handoff.md").read_text())

    def test_automatic_handoff_after_n_failures_and_timeout(self):
        self.enqueue("flaky", "HANDOFF_ON=failures:2")
        self.env.update(STUB_CLAUDE="fail", POLL_SEC="60")
        self.assertEqual(self.runner().returncode, 3)
        self.assertEqual(handoff.forced(self.queue, "flaky"), "claude")
        self.assertEqual(self.called(), ["claude"])  # waits for Claude, no early switch
        # Expire the retry explicitly so the assertions do not cross a wall-clock boundary.
        (self.queue / "state/flaky.claude.retry").write_text("0")
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(handoff.forced(self.queue, "flaky"), "codex")
        self.assertEqual(self.called(), ["claude", "claude", "codex"])
        self.assertIn("automatic: execution after 2 failures", (self.repo / ".az/flaky.handoff.md").read_text())
        self.calls.unlink()
        self.enqueue("slow", "TIMEOUT_MIN=1\nHANDOFF_ON=timeout")
        self.env.update(STUB_CLAUDE="sleep", TIMEOUT_UNIT_SEC="1")
        started = time.time()
        self.assertEqual(self.runner().returncode, 0)
        self.assertLess(time.time() - started, 20)
        self.assertIn("timeout after 1 s", (self.queue / "logs/slow.claude.1.log").read_text())
        self.assertEqual(handoff.forced(self.queue, "slow"), "codex")
        self.assertIn("automatic: timeout", (self.repo / ".az/slow.handoff.md").read_text())


class ScenarioTests(Base):
    def test_scenario_runs_stages_and_stops_for_confirmation(self):
        source = self.tmp / "mini.yaml"
        source.write_text(
            "name: mini\ntitle: Mini\nstages:\n"
            "  - id: analysis\n    role: analysis\n    executor: claude\n    fallback: [codex]\n"
            "  - id: coding\n    role: coding\n    executor: codex\n    switch_on: [quota, \"failures:2\"]\n"
            "  - id: tests\n    role: tests\n    executor: auto\n    confirm: \"Run the tests?\"\n")
        self.assertEqual(self.cli("scenario", "save", "mini", "--file", str(source)).returncode, 0)
        self.assertIn("mini", self.cli("scenario", "list").stdout)
        result = self.cli("scenario", "run", "mini", "--text", "Add search", "--repo", str(self.repo),
                          "--prefix", "s", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ПОДТВЕРЖДЕНИЕ", result.stdout)
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude", "codex"])
        self.assertEqual(self.runner().returncode, 3)
        self.assertEqual(self.called(), ["claude", "codex"])
        self.assertEqual(self.state("s-tests")["status"], "blocked")
        inbox = json.loads(self.cli("inbox", "list", "--json").stdout)
        self.assertEqual([(item["task"], item["question"]) for item in inbox], [("s-tests", "Run the tests?")])
        status = json.loads(subprocess.run([sys.executable, str(RUNNER), "--status-json"], env=self.env,
                                           capture_output=True, text=True).stdout)
        self.assertEqual(status["tasks"]["s-tests"]["status"], "blocked")
        self.assertEqual(self.cli("inbox", "answer", "s-tests", "yes").returncode, 0)
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude", "codex", "claude"])
        self.assertEqual(sorted(path.stem for path in (self.queue / "done").glob("*.md")),
                         ["s-analysis", "s-coding", "s-tests"])

    def test_builtin_scenarios_and_yaml_subset(self):
        names = {line.split()[0] for line in self.cli("scenario", "list").stdout.splitlines()}
        self.assertEqual(names, {"feature", "bugfix", "review", "docs", "images"})
        for path in sorted((AGENTS / "scenarios").glob("*.yaml")):
            data = miniyaml.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(miniyaml.loads(miniyaml.dumps(data)), data)
            for stage in data["stages"]:
                # Each criterion is a full sentence (an unquoted comma would split it).
                for criterion in stage["acceptance"]:
                    self.assertTrue(criterion[:1].isupper() and criterion.endswith("."),
                                    f"{path.name}:{stage['id']}: {criterion!r}")
            try:
                import yaml
            except ImportError:
                continue
            self.assertEqual(yaml.safe_load(path.read_text(encoding="utf-8")), data, path.name)
        for bad in ("a: &x 1\n", "a: {b: 1}\n", "a: 1\na: 2\n", "a:\n\t- b\n", "- a\n b: c\n"):
            with self.subTest(bad=bad), self.assertRaises(miniyaml.YAMLError):
                miniyaml.loads(bad)
        rejected = self.tmp / "bad.yaml"
        rejected.write_text("name: bad\nstages:\n  - id: x\n    role: coding\n    executor: nobody\n")
        self.assertEqual(self.cli("scenario", "save", "bad", "--file", str(rejected)).returncode, 1)


class ExecutorTests(Base):
    def test_registry_roles_and_safety_rules(self):
        registry = executors.load()
        self.assertFalse(registry["deepseek"]["enabled"])
        self.assertTrue(registry["deepseek"]["paid"])
        self.assertEqual(executors.order_for("coding"), ["claude", "codex"])
        self.assertEqual(executors.order_for("tests"), ["claude", "codex", "qwen"])
        self.assertEqual(executors.order_for("tests", critical=True), ["claude", "codex"])
        self.assertEqual(executors.order_for("tests", critical=True, allow_weak=True),
                         ["claude", "codex", "qwen"])
        self.assertEqual(executors.order_for("audit", executor="codex", fallback=["qwen"]),
                         ["codex", "qwen", "claude"])
        self.assertEqual(executors.order_for("images"), [])  # ComfyUI needs argv first
        result = self.cli("executors", "set", "qwen", "roles=coding")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.cli("executors", "set", "deepseek", "enabled=true", "argv=deepseek-cli").returncode, 0)
        self.assertNotIn("deepseek", executors.order_for("coding"))  # still needs ALLOW_PAID=on
        self.assertEqual(self.cli("executors", "set", "codex", "priority=0").returncode, 0)
        self.assertEqual(executors.order_for("coding"), ["codex", "claude"])

    def agent_cli(self, *args, data=None):
        env = self.env | {"HOME": str(self.tmp), "AZ_CENTER_ROOT": str(ROOT), "AZ_LOG_DIR": str(self.tmp / "logs")}
        return subprocess.run(["bash", str(AGENTS / "az-agents.sh"), *args], env=env,
                              input=json.dumps(data) if data is not None else "", capture_output=True,
                              text=True, timeout=15)

    def registry(self, action, data):
        result = self.agent_cli("agents", action, data=data)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_shared_order_and_literal_quota_fallback_for_runner_and_auto(self):
        marker = "fixture allowance consumed"
        for ident, command in (
            ("first", ["/bin/sh", "-c", f"echo '{marker}'; exit 1", "--"]),
            ("second", ["/bin/sh", "-c", "echo success > result", "--"]),
            ("disabled", ["/bin/sh", "-c", "touch unexpected", "--"]),
        ):
            self.registry("save", {"id": ident, "values": {"enabled": ident != "disabled", "title": ident,
                          "roles": ["coding"], "limit_markers": [marker], "argv": command,
                          "interactive_argv": command}})
        self.registry("order", {"order": ["disabled", "first", "second", "claude", "codex", "qwen"]})
        self.registry("preferences", {"max_attempts": 2, "cooldown_seconds": 60})
        (self.queue / "pending/example.md").write_text(
            f"REPO={self.repo}\nROLE=coding\nOUTPUT=result\n\nWork\n")
        result = self.runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("STOP: first; quota", (self.repo / ".az/example.ledger.md").read_text())
        self.assertIn("DONE: second", (self.repo / ".az/example.ledger.md").read_text())
        self.assertFalse((self.repo / "unexpected").exists())
        self.assertGreater(int((self.queue / "state/first.blocked").read_text()), time.time())
        (self.queue / "state/first.blocked").unlink()
        (self.repo / "result").unlink()
        env = self.env | {"HOME": str(self.tmp), "AZ_CENTER_ROOT": str(ROOT), "AZ_LOG_DIR": str(self.tmp / "logs")}
        command = ["bash", str(AGENTS / "az-agents.sh"), "auto", "--dir", str(self.repo), "--prompt", "Fixture"]
        auto = subprocess.run(["script", "-qec", shlex.join(command), "/dev/null"], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        self.assertEqual(auto.returncode, 0, auto.stdout + auto.stderr)
        self.assertLess(auto.stdout.index("Агент first"), auto.stdout.index("Агент second"))
        self.assertFalse((self.repo / "unexpected").exists())
        self.assertTrue((self.repo / "result").is_file())

    def test_deepseek_key_and_critical_task_gate(self):
        enable = {"id": "deepseek", "values": {"enabled": True, "model": "fixture-model"}}
        self.assertEqual(self.agent_cli("agents", "save", data=enable).returncode, 1)
        key = secrets.token_urlsafe(36)
        account = self.agent_cli("accounts", "save-key", data={"provider": "deepseek", "key": key})
        self.assertEqual(account.returncode, 0, account.stdout)
        self.registry("save", enable)
        self.registry("order", {"order": ["deepseek", "claude", "codex"]})
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        codex = bin_dir / "codex"
        codex.write_text("#!/usr/bin/env python3\nimport os, sys\n"
                         "key = os.environ['DEEPSEEK_API_KEY']\n"
                         "assert all(key not in arg for arg in sys.argv)\n"
                         "assert 'model_providers.az_api.base_url=\"https://api.deepseek.com\"' in sys.argv\n"
                         "print(key)\n")
        codex.chmod(0o700)
        self.env.update(HOME=str(self.tmp), PATH=f"{bin_dir}:{self.env['PATH']}")
        for name in ("critical", "opted-in", "removed"):
            if name == "opted-in":
                self.registry("preferences", {"allow_critical_paid": True})
            if name == "removed":
                self.assertEqual(self.agent_cli("accounts", "remove-key", data={"provider": "deepseek"}).returncode, 0)
            (self.queue / f"pending/{name}.md").write_text(
                f"REPO={self.repo}\nROLE=coding\nCRITICAL=yes\nVERIFY=true\n\nFixture\n")
            result = self.runner()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name, agent in (("critical", "claude"), ("opted-in", "deepseek"), ("removed", "claude")):
            log, = (self.queue / "logs").glob(f"{name}.{agent}.*.log")
            self.assertTrue(key not in log.read_text())
        self.assertIn("[REDACTED]", (self.queue / "logs/opted-in.deepseek.1.log").read_text())

    def test_custom_command_with_accounts_key_can_be_enabled(self):
        key = secrets.token_urlsafe(36)
        argv = ["/bin/sh", "-c", 'test -n "$EXAMPLE_API_KEY" && echo success > result', "--"]
        values = {"title": "Keyed fixture", "roles": ["coding"], "api_key_env": "EXAMPLE_API_KEY",
                  "interactive_argv": argv, "argv": argv}
        self.registry("save", {"id": "keyed", "values": values | {"enabled": False}})
        enable = {"id": "keyed", "values": {"enabled": True}}
        self.assertEqual(self.agent_cli("agents", "save", data=enable).returncode, 1)
        saved = self.agent_cli("accounts", "save-key", data={"provider": "keyed", "key": key})
        self.assertEqual(saved.returncode, 0, saved.stdout)
        registry = self.registry("save", enable)
        row = next(entry for entry in registry["agents"] if entry["id"] == "keyed")
        self.assertEqual((row["state"], row["interactive"], row["paid"]), ("ready", True, True))
        self.env["HOME"] = str(self.tmp)
        (self.queue / "pending/example.md").write_text(
            f"REPO={self.repo}\nROLE=coding\nEXECUTOR=keyed\nEXECUTOR_LIST_ONLY=yes\nOUTPUT=result\n\nWork\n")
        result = self.runner()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_local_safety_instruction_and_explicit_attempt_cap(self):
        from agent_registry import adapter_env, codex_options
        registry = executors.load()
        self.assertNotIn("AZ_AGENT_SYSTEM_INSTRUCTIONS", adapter_env(registry["qwen"]))
        self.assertEqual(codex_options(registry["qwen"]), [])
        self.registry("preferences", {"safe_local": True, "max_attempts": 1})
        self.assertIn("developer_instructions=", " ".join(codex_options(registry["qwen"])))
        self.assertNotIn("AZ_AGENT_SYSTEM_INSTRUCTIONS", adapter_env(registry["codex"]))
        self.env["STUB_CLAUDE"] = "quota"
        (self.queue / "pending/example.md").write_text(f"REPO={self.repo}\nROLE=coding\nOUTPUT=result.md\n\nFixture\n")
        self.assertEqual(self.runner().returncode, 4)
        self.assertEqual(self.called(), ["claude"])
        self.assertEqual(self.runner("retry", "--task", "example").returncode, 0)
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude", "codex"])

    def test_legacy_tasks_unchanged_and_sorted_by_name(self):
        for name in ("b-legacy", "a-legacy"):
            (self.queue / "pending" / f"{name}.md").write_text(f"REPO={self.repo}\nVERIFY=true\n\nWork\n")
        self.assertEqual(self.runner().returncode, 0)
        self.assertEqual(self.called(), ["claude"])
        self.assertTrue((self.queue / "done/a-legacy.md").is_file())
        self.assertFalse((self.repo / ".az/a-legacy.handoff.md").exists())
        self.assertFalse((self.queue / "state/a-legacy.executor").exists())
        self.assertEqual(self.state("a-legacy")["status"], "done")


if __name__ == "__main__":
    unittest.main()
