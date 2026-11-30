---
name: az-center-control
description: Manage local AZ AI Center tasks, schedules, incoming decisions, models, services and profiles through MCP or the AZ Agents CLI.
---

Use the `az-ai-center` MCP server. In AZ AI Center, open Accounts to register Claude Code, Codex or both, then restart those clients. The equivalent command in their Linux or WSL environment is `az-agents mcp install --target all`.

Read `status` first. Select one of the configured Runner homes if the user is working outside the primary queue. Use `task_list` and `task_show` to check the queue. Use `task_add` for a local task with an absolute Git worktree, a prompt and acceptance criteria. For future work use `schedule_add` with a timestamp including its UTC offset or a five-field UTC cron expression. Check `schedule_list` to verify the next occurrence.

Use `decisions_list` to show the question, choices and recommendation. Obtain the user's explicit choice before calling `decisions_answer` with its task, decision ID, revision, one-based option and `confirm: true`. Ask for explicit confirmation before calling `task_cancel` or `models_remove` with `confirm: true`. Never infer approval from an agent's recommendation. Keep credentials out of task prompts and decision text.

Use the same JSON arguments on standard input with `az-agents task|schedule|decisions ACTION --json` if MCP is unavailable. Prefer a read-only `doctor_run` before troubleshooting changes.

To request a decision during a queued task, add a unique `## D-123 …` section to the project’s DECISIONS.md. Include `- Task: <queue ID>`, `- Question: …`, a separate `- Option: …` per choice and `- Recommendation: …`. Leave the Answer field for the user.
