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

### Планы, исполнители, передача и сценарии

Очередь можно собрать из одного запроса или списка задач. План строит модель
с ролью `analysis` (по умолчанию Claude, при лимите — Codex) в пустой папке и без
права правок. Runner проверяет план: уникальные id, известные роли и исполнители,
критерии готовности, отсутствие циклов в зависимостях, запрет критичных задач для
локальной модели без `--allow-weak`. План показывается целиком (включая каждый
`VERIFY`, который будет выполнен локально) и попадает в `pending/` только после
подтверждения.

```bash
az-agents plan --text "Добавить форму входа с тестами" --repo ~/work/app
az-agents plan --file tasks.md --repo ~/work/app --no-model --yes   # одна задача на строку списка
az-agents plan list | show ID | confirm ID | discard ID
```

Черновики хранятся в `RUNNER_HOME/plans/*.json`. Подзадачи становятся отдельными
задачами `ЗАДАЧА--подзадача`, которые идут по порядку; родительская задача ждёт их
и проверяет результат. Каждая задача пишет итог в `.az/results/<задача>.md`
рабочей папки (`.az/` исключён из Git).

```bash
az-agents queue list [--json]               # порядок, статус, приоритет, исполнитель, следующий шаг
az-agents queue show TASK
az-agents queue edit TASK [--set KEY=VALUE]  # без --set открывает $EDITOR; циклы REQUIRES отклоняются
az-agents queue move TASK --before|--after OTHER | --first | --last
az-agents queue priority TASK 1..5           # 1 — первой среди готовых
az-agents queue remove TASK [--force]        # переносит файл в RUNNER_HOME/removed/
az-agents queue pause|resume TASK
```

Состояние очереди — `state/queue-state.json`: для каждой задачи статус
(`pending`, `running`, `waiting`, `paused`, `blocked`, `done`, `failed`), исполнитель,
попытка, время и следующий шаг. Runner и CLI обновляют файл атомарно под блокировкой.
Приоритет и ручной порядок хранятся там же; без этого файла порядок — по имени, как раньше.

**Исполнители.** Реестр `az-agents executors list` содержит `claude`, `codex`,
`qwen` (локальная модель через Ollama), `comfyui` (изображения) и `deepseek`.
У каждого есть приоритет (меньше — раньше), роли (`analysis`, `coding`, `images`,
`audit`, `tests`, `report`) и порядок переключения. Изменения пишутся в
`~/.config/az-agents/agents.json`, прежний `executors.json` читается как слой настроек:

```bash
az-agents executors set codex priority=0
az-agents executors set qwen model=qwen3.5:9b
az-agents executors set comfyui 'argv=["/path/to/approved-comfy-script"]'
```

DeepSeek платный и по умолчанию выключен. Выберите модель и включите его в
разделе «Агенты» после ввода ключа в «Аккаунтах». Старые командные адаптеры
с `paid=true` по-прежнему учитывают `ALLOW_PAID=on`. Использование платных
исполнителей в задачах `CRITICAL=yes` разрешается отдельной галочкой в «Агентах».
Локальная текстовая модель берёт только роли `audit` и `tests`; критичная задача уходит ей только с `ALLOW_WEAK=yes`
или при явном `EXECUTOR=qwen`. ComfyUI запускается только после настройки `argv`.

Заголовки задачи (все необязательны; без `ROLE`/`EXECUTOR` задача выполняется
прежним способом):

```text
ROLE=coding                  # AUTO-выбор исполнителя по роли и приоритету
EXECUTOR=codex               # или назначить вручную (auto по умолчанию)
FALLBACK=claude              # запасные исполнители этапа
HANDOFF_ON=quota,failures:2,timeout   # правила автоматической передачи (это значение по умолчанию)
TIMEOUT_MIN=90               # прервать попытку и применить правило timeout
CONFIRM=Запустить тесты?     # перед стартом задать вопрос во «входящие решения»
```

**Передача.** `az-agents handoff TASK --to codex [--reason T] [--next T]` и обратно
`--to claude`. Перед передачей runner пишет снимок `.az/<задача>.handoff.md`:
DONE-шаги из журнала, изменённые файлы, `git diff --stat`, результаты проверок и
следующий шаг, и добавляет строку `HANDOFF:` в журнал и `.az/HANDOFF.md`. Новый
исполнитель получает указание прочитать снимок. Автоматическая передача
срабатывает по `HANDOFF_ON`: лимит, N ошибок подряд у исполнителя, таймаут.
Назначенный исполнитель закреплён за задачей (`state/<задача>.executor`) до
следующего правила или ручной передачи. Задачу держит блокировка
`state/task-*.lock`: пока идёт попытка, второй исполнитель и `handoff` её не получат.

**Сценарии.** `az-agents scenario list|show|run|save`. Встроенные:
`feature` (Разработка функции), `bugfix` (Исправление ошибки), `review` (Ревью),
`docs` (Документация), `images` (Изображения) в `agents/scenarios/*.yaml`;
сохранённые — в `RUNNER_HOME/scenarios/` и имеют приоритет по имени.

```bash
az-agents scenario run feature --text "Поиск по заметкам" --repo ~/work/app
az-agents scenario save my-feature --from feature    # копия для правки
az-agents scenario save my-feature --file my.yaml
az-agents inbox list                                  # вопросы этапов с confirm
az-agents inbox answer TASK yes|no
```

Этап сценария: `id`, `title`, `role`, `executor`, `fallback`, `switch_on`,
`timeout_min`, `confirm`, `prompt`, `acceptance`, `verify`, `critical`, `priority`.
Файлы читает встроенный парсер подмножества YAML (без якорей, тегов и flow-словарей),
сторонние пакеты не нужны. Этап с `confirm` останавливается со статусом `blocked`,
пока пользователь не ответит; вопрос виден в `inbox`, в `--status-json` и в причинах hold.

### AI Skills / Agent Kit

Agent Kit combines skills from several sources (skill sets) plus your own
skills, and lets you choose skills independently for each provider and project.

```bash
az-agents skills sources                      # name, type, enabled, license, skills, revision, location
az-agents skills add-source --name az-agent-kit --git https://github.com/a-zcare/az-agent-kit --ref main
az-agents skills add-source --name team --path ~/work/team-skills          # link, read live
az-agents skills add-source --name snapshot --path ~/work/team-skills --copy
az-agents skills update-source --name az-agent-kit    # fetch, verify, pin the new commit
az-agents skills rollback --name az-agent-kit         # back to the previous pin
az-agents skills disable-source --name team           # or enable-source
az-agents skills remove-source --name snapshot
az-agents skills license --name az-agent-kit
az-agents skills enable                               # global switch; disable stops prompt injection
```

#### Kit engine (`az-agents kit`)

AZ Agent Kit 2.0 adds an engine (`azkit`) for routing, context budgets, profession
profiles, providers, memory, handoff and evaluation. AZ AI Center runs it only from
a checkout you name; code in fetched Git sources is never executed.

```bash
git clone https://github.com/a-zcare/az-agent-kit ~/work/az-agent-kit   # review it first
az-agents kit configure ~/work/az-agent-kit     # or set AZ_AGENT_KIT_HOME
az-agents kit where
az-agents kit route "fix the failing login test" --explain
az-agents kit context --skills az-review --level compact --report
az-agents kit profiles resolve developer,designer
az-agents kit skills evaluate az-review --provider mock --repeats 3
az-agents kit unconfigure
```

`az-agents profile ...` stays the launcher's own profiles; kit profiles are under
`az-agents kit profiles ...`. A path inside `~/.local/share/az-agents/kits` or
`custom`, a folder owned by another user or a world-writable file is refused.
The web launcher's Agent Kit page is unchanged and does not show the engine.

#### Sources

- **Git** sources are fetched into a private bare clone in
  `~/.local/share/az-agents/kits/<name>` and pinned to a commit. Nothing is
  checked out or executed: no installers, hooks, submodules, LFS filters or
  scripts of the source run. `update-source` fetches the ref, checks that the new
  commit still has skills and a root `LICENSE`, and only then pins it; otherwise
  the previous pin stays. `rollback --name N` checks the previous catalog and
  returns to its pin. If that revision has no license, the source is disabled.
  Rollback preserves the cached Git objects and snapshots.
- **Local** sources link to a folder without copying and are read live.
  `--copy` stores a snapshot in `kits/<name>/<digest>`; `update-source` takes a
  new snapshot and `rollback` returns to the previous one. Removing a linked
  source never touches the folder; removing a git or copied source deletes only
  its directory under `kits/`.
- A source provides `.agents/skills/<name>/SKILL.md` (or `skills/<name>/SKILL.md`)
  and a `LICENSE` (`LICENSE.md`, `LICENSE.txt`) in its root. A source without a
  license is added **disabled** with a warning and cannot be enabled until a
  license appears and `update-source` sees it.
- **Priority** for equal names: own skills, then sources from top to bottom of
  `sources`. `status` shows for every skill the source and revision that wins
  and the shadowed ones; `preview` headings carry the source, e.g.
  `## az-delivery (az-agent-kit@d93f8dc)`.

#### Own skills

```bash
az-agents skills custom --skill my-skill --dir ~/skills/my-skill            # folder with SKILL.md (+ LICENSE)
az-agents skills custom --skill my-skill --file ~/SKILL.md --license-file ~/LICENSE --copy
az-agents skills remove-custom --skill my-skill
```

Without `--copy` the files are linked; with `--copy` they are copied to
`~/.local/share/az-agents/custom/<name>` (removed again by `remove-custom`).
The `name:` in the SKILL.md front matter must match `--skill`.

#### Migration from the AI-TEACHER checkout

Older installs pinned revisions of `~/work/AI-TEACHER`; they appear as the
legacy source `az-agent-kit`. `az-agents skills migrate` replaces it with the
git source `https://github.com/a-zcare/az-agent-kit` (`main`, pinned to the
current commit) and keeps all project selections. The legacy `versions` key in
`skills.json` mirrors the first enabled git source for older readers.

In the Windows window, **AI Skills / Agent Kit** offers Sources, Add source from
folder… (folder picker, converted to a WSL path, link or copy), Add source from
Git URL…, Remove/Update/Rollback/Enable/Disable source…, Add own skill… and
Remove own skill….

#### Selecting skills

```bash
az-agents skills preview --provider codex --skill az-delivery
az-agents skills select --provider codex --project /path/to/project --skill az-delivery
```

`remove` unregisters all sources (linked folders are kept) while preserving
local selections; a selected skill that becomes unavailable is skipped with a
warning. Review the text and license before selecting a skill.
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

Only regular `SKILL.md` files enter the catalog (committed blobs for git
sources; no symbolic links for folders). The kit reads their text and root
license without loading source installers, Git submodules or vendor tools. Compatibility means the adapter can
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

### Local Ollama models

`az-agents models list` shows the inventory and resources. `az-agents models job`
shows progress and the most recent result. All subcommands return JSON.

Pass a JSON object on standard input for changes. Use `models preview` with
`source` (`ollama`, `hf` or `gguf`) and `value` (model, link or local path).
For GGUF, also pass the destination `name`. To run `models start`, send the same
fields plus `size` and `name_checked` from the preview's `size` and `name`.
`models default` takes the installed `name` and writes the Qwen AUTO default to
the shared agent registry. `models remove` takes the installed `name` and
requires `confirm: true`.
