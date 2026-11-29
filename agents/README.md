# AZ AI Center 3.0

Из checkout az-local-ai в WSL запустите:

```bash
./agents/install.sh
```

Запустите **AZ AI Center** через рабочий стол или меню «Пуск». EXE и файлы окна
установлены в `%LOCALAPPDATA%\AZ AI Center`. Прежние установки сохраняются.
Окно использует установленный локальный стек `~/local-ai/ai.sh`, а очередь —
`~/az-runner`. Установка и открытие окна не запускают локальные сервисы.

Полные права действуют только в текущем окне после подтверждения. Папка проекта и включение локального режима сохраняются. Допуск Qwen в AUTO
задаётся для каждого запуска. Кнопка Qwen при необходимости запускает только
Ollama. Остальные сервисы запускаются отдельными кнопками.
Без Ollama доступны облачные агенты. **Auth and limits** показывает состояние
входа и известные сроки восстановления, без запроса к модели. Повтор после
сообщения с временем и зоной назначается на указанное время с запасом 10 секунд.
При неизвестном времени окно показывает вычисленное время повторной попытки,
а размер квоты остаётся неизвестным.

## Очередь

```bash
~/az-runner/az-agent-runner.sh --status
~/az-runner/start.sh --task 03-stage3-security
~/az-runner/az-agent-runner.sh pause
~/az-runner/az-agent-runner.sh resume
~/az-runner/az-agent-runner.sh retry --task NAME
```

`start.sh` подключается к существующей tmux-сессии или создаёт её. С `--detach`
он оставляет её в фоне. Пауза применяется перед следующей попыткой. Для
прерывания текущей попытки подключитесь к сессии и нажмите Ctrl+C.
В очередь добавляют Markdown-файл в `pending/` с заголовком:

```text
REPO=/path/to/repo
AGENT=auto
OUTPUT=reports/result.md
VERIFY=test -s reports/result.md && git diff --check

Описание задачи.
```

Достаточно `OUTPUT` или `VERIFY`. Для задач с несколькими критериями используйте
оба. `VERIFY` выполняется локально в рабочей папке. Для некритичной задачи можно
добавить `LOCAL_OK=yes`. Без этой отметки автоматическая очередь выбирает
облачных агентов. `--task NAME` ограничивает запуск одним элементом.
Порядок предпочтения проверяется на границе каждой попытки.
Логи находятся в `~/az-runner/logs`, контрольные записи в `.az` рабочей папки.

DeepSeek предусмотрен как отдельный пример для LiteLLM
(`configs/litellm/deepseek-model.example.yaml`). Он не загружается автоматически.
Для его ручного подключения требуется отдельное решение и API-ключ.

### Agent order and queue controls

Use `az-agents setting AGENT_ORDER codex,claude,qwen` to set a default order, or set
`ORDER=codex,claude` on a queue task. Set `AGENT=claude`, `AGENT=codex`, or
`AGENT=qwen` to pin a task. Without an explicit order, the task category
can prefer Claude for architecture, Codex for development and testing, and Qwen
for routine work when the task also declares `LOCAL_OK=yes`. `CRITICAL=yes` prevents local fallback. Use
`REQUIRES=first-task second-task` to wait for explicit predecessors. A file
`state/<task>.hold` holds that task while the runner checks the rest of the queue.
Keep queue definitions private and review them before resuming. `VERIFY` is a
shell command run under the queue owner's WSL account.

`~/az-runner/start.sh --detach` starts the queue and stays active after its
terminal detaches while WSL is running. `~/az-runner/start.sh --stop` interrupts
the current attempt, preserving the queue and Git worktree. Start again after a
WSL or Windows restart. The runner rechecks interrupted attempts with a
configured verifier. Use a verifier that can distinguish fresh, complete work
from an already present output file.

### AI Skills / Agent Kit

Register a reviewed revision in the separate local AI-TEACHER checkout
and choose skills independently for each provider and project.

```bash
az-agents skills install --source ~/work/AI-TEACHER --revision HEAD
az-agents skills license
az-agents skills preview --provider codex --skill az-delivery
az-agents skills select --provider codex --project /path/to/project --skill az-delivery
az-agents skills enable
```

`status` lists the installed revisions, catalog and supported adapters.
Use `update` after reviewing the revision in the checkout and `rollback` to
restore the previous pin. `disable` stops prompt injection. `remove` unregisters
the upstream catalog while preserving the checkout and local selections.
`custom --skill name --file /path/to/SKILL.md --license-file /path/to/LICENSE`
registers a personal skill. Review the text and license before selecting a skill.
Selection with `--skill auto` uses the task's `CATEGORY` for architecture,
development, testing and documentation. Use repeated `--skill` flags for an
explicit set. Claude, Codex GPT and Codex Qwen receive project instructions only
when a selection is active. Ollama callers can use the prompt preview.
Launch Aider as `az-agents aider --dir /path/to/project` to pass the selected
instructions as a temporary read-only conventions file. The Windows button uses
the same command. Continue's Windows button writes the selected rule through
`az-agents skills apply-continue --project /path/to/project` before opening VS
Code. It preserves manually edited rules. Disable or remove the kit to clean up
unmodified generated rules. Continue rule updates apply the next time you open a
project through the launcher. Future provider names can register a supported
adapter via `select --provider <name> --adapter <format>`.

Only regular, committed `.agents/skills/*/SKILL.md` files enter the upstream
catalog. The kit reads their text and root license without loading upstream
installers, Git submodules or vendor tools. Compatibility means the adapter can
render the selected instruction format. Individually review any optional tools a
skill references, and confirm publisher terms before redistribution.

For deterministic work, set `AGENT=script` and `SCRIPT=path/to/approved-script`.
The runner executes the file directly inside the task worktree and applies the
same completion checks. Review task scripts and verifiers before enqueueing.
Use Git, Python or Bash in that script for repeatable local work.

### Local research and project context

Enable Local AI, then add any of these headers to a queue task:

- `PUBLIC_TOPIC=python` requests public documentation for a topic from the
  built-in catalog. Current topics are python, git, qdrant, ollama, docker and
  continue. Outbound SearXNG queries come exclusively from that catalog.
- `DOCS=README.md docs/guide.md` selects project-local Markdown, reStructuredText
  or plain text. Each project uses its own Qdrant collection and private cache.
  An index revision ensures that only currently selected content can be retrieved.
- `LOCAL_CONTEXT=yes` uses Ollama Qwen for short advisories based on the task,
  retrieved excerpts and the previous attempt's log tail, if present.
- `SKILLS=auto` selects the reviewed Agent Kit workflow for the resulting
  category. An explicit project/provider selection takes precedence.

Local context reports and their source references are stored under
`~/az-runner/state/context/`. The runner log points to each report. Search
results contribute allowlisted HTTPS source URLs only. Retrieved documents,
logs and generated summaries remain advisory local artifacts. Execution
agents receive neither retrieved text nor model-written instructions. The
only automated inputs from classification are fixed task categories. The Ollama
metadata must identify installed weight blobs before documents or logs are sent. Local
services start through the existing Local AI service controller when needed.
Cloud execution remains available when Local AI is off or enrichment fails.
Reindexing replaces obsolete chunks in the project's managed collection. Treat
the Qdrant storage and local report directory as private project data.
