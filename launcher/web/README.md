# AZ AI Center (new) — web launcher

Preview of the single launcher for Windows and Linux. It is installed **next to** the classic
AZ AI Center window, which keeps working unchanged until the owner decides to switch.
This preview includes the classic window controls and embedded Chat and Images.
Settings and session controls are available from the launcher and its local CLI.

## Architecture

| Part | What it does |
| --- | --- |
| `server.py` | Python standard library HTTP server. Listens on `127.0.0.1` only (not configurable), default port 8770 (next free up to 8789). |
| `static/` | Plain HTML, CSS and JavaScript. No CDN, no Node build, no external requests. Strings in `static/i18n/en.json` and `ru.json`. |
| `app.py` | Window (pywebview: WebView2 on Windows, WebKitGTK on Linux) and tray icon (pystray on Windows, Ayatana AppIndicator on Linux). When a tray is available, minimizing or closing the window hides it to the tray; **Quit** in the tray closes it. Without pywebview it opens an Edge app window (Windows) or the browser. |
| `install.sh` | Installs the runtime and the shortcut/`.desktop` entry, or removes them (`--uninstall`). |
| `install-windows.ps1` | Windows part, called by `install.sh` from WSL. |

Service, agent, runner and Agent Kit operations use the existing `az-agents`, stack controller
and runner commands. The runtime carries its own copy of `agents/`. Configuration and runner
state are shared across the launchers. The web launcher uses the last selected folder
unless an explicit project default is set in Settings.

Services opens each application after its HTTP readiness check succeeds. It uses the alternate
loopback hostname for the application so the browser does not forward the launcher cookie.
Agents and Runner open interactive commands in a native WSL or Linux terminal. You can type a
project path or use the desktop folder picker. On Linux the picker uses Zenity or KDialog when
installed. On Windows, the sign-in option manages the new launcher's own Startup shortcut.

**Windows.** The server runs in WSL. `app.py` runs with Windows Python from
`%LOCALAPPDATA%\AZ AI Center New\venv`, starts the server through
`wsl.exe -d <distro> -u <user> --exec python3 …/server.py ensure` and opens
`http://launcher.az-ai.localhost:<port>` (WSL forwards the Windows loopback connection).
This uses the WebView2 that ships
with Windows 11 and needs no compiled helper.

**Linux.** The server and WebKitGTK window both run natively. The [Linux installation
section](../../README.md#linux) covers packages, the launcher menu, browser-only mode
and optional systemd sign-in startup. The desktop venv stays beside the versioned
runtime so manual updates and rollback can keep using it.

## Chat and Images

- **Chat** starts Open WebUI through the stack controller. **Images** starts or stops the
  local ComfyUI process and shows its full workflow editor, including the checkpoint picker.
  Both sections show the service state and offer **Open separately** when the app is ready.
  Open WebUI keeps its own sign-in and chat history.
- Initialize a fresh optional stack with the web runtime’s `az-agents.sh stack init`.
  Its Open WebUI instance gets a local ComfyUI connection at `http://127.0.0.1:8190`
  and the repo’s Fast workflow. The default is DreamShaper XL Turbo at 768×768,
  six steps and one image. Install the checkpoint in `ComfyUI/models/checkpoints`.
  The Images section does not download checkpoints. The stack controller starts a native
  ComfyUI process with `--lowvram` when no matching user service manages it.
- For an existing Open WebUI stack, use **Chat → Open image settings** as an Open WebUI
  administrator. The new stack initializer does not overwrite existing Compose files
  or Open WebUI settings. Enable **Image Generation**, add or edit a **ComfyUI** connection
  with URL `http://127.0.0.1:8190`, then import **Download default workflow** from the launcher.
  Map model to node 1 (`ckpt_name`), prompt to node 2 (`text`), width and height to
  node 4, and steps and seed to node 5. Set the size to 768×768 and steps to 6 for
  DreamShaper XL Turbo. Verify the connection with ComfyUI running, add installed compatible
  checkpoint names as **Model IDs**, and choose the default in image settings.
  Grant access to the users who need the connection. Each chat can then select among
  the enabled image models.
- In a local Ollama chat, turn on **Image** from the composer’s **+** menu and send a
  request such as `нарисуй оранжевую лодку на синем озере`. Native function calling
  requires a chat model that supports tools. With the shipped Open WebUI version you
  can also select **Legacy** function calling for this chat to send the prompt to the
  image backend directly. Open **Images** and stop ComfyUI when done to free its memory.
  If an Ollama model is still resident, run `ollama stop <model>` after its chat finishes.

## Accounts

**Accounts** shows the sign-in status of Claude Code and Codex, GitHub CLI status and
reported scopes for github.com, and the local Ollama service and model list. Ollama's
terminal buttons manage the ollama.com sign-in; local models work independently.
GitHub sign-in uses HTTPS as the Git protocol. Refresh the section after completing a
terminal sign-in or sign-out. The section can be detached from the sidebar and disabled
in Settings. The top bar shows the CLI status alongside the runner and service indicators.

An API provider is a remote `command` executor with an `api_key_env` field in the executor
registry. For example, DeepSeek declares `DEEPSEEK_API_KEY`. A saved key is shown as a
fixed-length mask with its modification time. Save or remove keys in Accounts, or use
`az-agents accounts save-key` and `az-agents accounts remove-key` with a JSON object on
stdin. The web launcher and CLI store API keys in `~/.config/az-agents/secrets.env` with
mode `0600` on Linux or in WSL.

Saving a key leaves the executor and paid-use settings as configured. A runner task
selecting an enabled adapter receives its key through the named environment variable.
Configure the adapter to use that variable directly and treat it as sensitive.
The runner masks exact occurrences of the key in adapter output before logging it.

## Agents

**Agents** uses the same registry as Runner and `az-agents auto`. Use the up and
down buttons to set the default fallback order. Roles and explicit stage choices
still apply. Each agent has an enable switch and a model field. Leave the model
empty to use the CLI's default for the built-in subscription or local adapters.
Qwen also requires the launcher-wide local AI switch and an installed model.
Save the cooldown and attempt limit in **Agents**. A later reported provider reset
extends the cooldown. Returning a failed task to the queue starts a new attempt budget.

DeepSeek and other API providers are paid. Set a spending limit with the provider
before enabling an agent. Choose a model supported by that provider's Responses
API and enter the key in **Accounts**. Keys are supplied via environment only.
The **Allow paid agents to receive critical tasks** checkbox is off by default.
Detaching Agents and setting its visibility work through the standard sidebar and
**Settings → Interface** controls.

Add a custom command with one argument array for the terminal and one for Runner.
The adapter receives the prompt as the last argument, the configured model as
`AZ_AGENT_MODEL`, and a selected credential in its named `*_API_KEY` variable.
Enter quota markers as literal phrases, one per line. Use the Codex API adapter
for an HTTPS endpoint that implements the OpenAI Responses API.
[DeepSeek Codex integration](https://api-docs.deepseek.com/quick_start/agent_integrations/codex/)

**Settings → Local models** has an optional safety instruction. It is off by
default. Built-in Qwen receives it through Codex's developer instructions. A
custom local text adapter must forward `AZ_AGENT_SYSTEM_INSTRUCTIONS` as its
system instruction. The launcher does not filter content. Cloud provider
policies apply as usual.

`az-agents agents status|save|order|preferences` returns JSON. Writes read one JSON
object on stdin and save settings to `~/.config/az-agents/agents.json`, or the
equivalent under `$XDG_CONFIG_HOME`. Existing `executors.json` overrides and legacy
switches are read as defaults. A saved agent order takes priority over the legacy
global default. For an unchanged classic installation, run the new CLI from the
web runtime. For example, to inspect the registry:

```sh
runtime="${XDG_DATA_HOME:-$HOME/.local/share}/az-ai-center/web/current"
AZ_CENTER_ROOT="$runtime" bash "$runtime/agents/az-agents.sh" agents status
```

## Runner

Open **Task queues** and select a runner. Set `RUNNER_HOMES` to a colon-separated
list in the AZ Agents config to register additional locations. The default discovery
uses `RUNNER_HOME`, `~/az-runner` and existing `~/az-runner-*` queues. The top bar
shows status and current work across the discovered queues. The arrow beside Task
queues opens a separate window when pop-outs are enabled in Settings.

- **Queue** shows pending, done, failed and held tasks, active limits and the current
  log tail. Pause takes effect between attempts. Stop interrupts the current attempt
  and leaves its task pending. Start uses the selected runner's background tmux
  session. Use **Return to queue** for a failed task. Edit priority, dependencies and
  order within a priority. Handing off a running task requires stopping its current
  attempt. Confirmation holds use their own approve and reject buttons.
- **New task** accepts a WSL/Linux or Windows project folder, Agent Kit skills, saved
  roles and formats, executor order, permissions and completion criteria. It previews
  the exact Markdown file before creating it. The runner uses the automatically
  assigned `.az/results/<task>.md` location and verifies that the report has content.
  An optional shell verification command runs in the project as the queue owner
  after a successful attempt. Review it in the preview. A local-only task uses the
  runner's safe invocation. Private and owner-approved options also require the
  runner's full mode and the approval recorded in the task. Reusable templates save
  the task text, criteria, roles, format and executor choices. Project paths, remote
  permissions, dependency IDs and shell checks are chosen per task.
- **Plans** accepts a list or a request. It can split a list locally or ask an enabled
  subscription model for a draft. **Scenarios** edits stage order, executor, fallback
  and confirmation question. Local scenarios are saved per runner and appear in
  Plans. Review the generated task files before confirming. Confirmation questions
  appear in Queue when their stage becomes eligible.
- **Statistics** uses the last 30 days of events in the bounded tail (2 MiB) of
  `logs/runner.log`. Recent attempts and limit events are listed individually.
  New runner versions record terminal outcomes, elapsed attempts, quota retry
  times and subsequent observed recovery. Older logs contribute only what they
  recorded. Paid adapters can report a provider billing receipt as
  `AZ_RUNNER_COST USD 0.0123` on its own line near the end of output. The runner
  aggregates recorded amounts by executor and currency. It displays missing
  observations as missing data and never estimates remaining quota or API costs.

The backend command is `az-agents runner-window ACTION` with a JSON object on
stdin and JSON on stdout. It uses the selected `RUNNER_HOME`. Task files remain
compatible with the [existing queue format](../../agents/README.md#очередь).

## Models

The catalog shows each local Ollama model's size and last modified time. The
Qwen marker shows the shared AUTO default. LiteLLM and Open WebUI markers use
the local stack configuration. An Open WebUI availability marker means the
configured Ollama connection can offer the model. Open WebUI's own per-user
choices and filters are managed in Open WebUI.

Choose **Ollama library**, **Hugging Face**, or **GGUF file**, then **Check size**.
A Hugging Face repository URL or `hf.co/user/repo[:quant]` selects a quantization.
For a GGUF in the root of the default branch, a `/blob/main/…` file
link selects its filename as the Ollama tag. The desktop file picker selects a
local GGUF. In the browser you can paste the full path. In WSL, Windows drive
paths and paths in the launcher's WSL distribution are supported. The file
stays on your computer and is imported into Ollama with a temporary Modelfile.

The estimate uses the registry's model layers or the GGUF file size, and can
overestimate disk usage when blobs are shared. **Start installation** becomes
available after the size and free space are known. Disk space refers to the
Ollama store filesystem, which can be inside WSL. If Ollama uses a custom
storage path that the launcher cannot determine, set `AZ_OLLAMA_MODELS_DIR`
in the az-agents config to the actual store path. VRAM is shown for GPUs that
report dedicated memory through NVIDIA or Linux AMD interfaces. The current
installation is visible in the top bar and can finish while the window is
closed, as long as WSL/Linux remains running.

Selecting a Qwen AUTO default updates the agent registry. Existing agent
order, role and scenario settings still govern when AUTO can use Qwen.
Review the model publisher's terms before installing a model.

## Save and resume a session

**Stop all and save** pauses every discovered queue (`RUNNER_HOMES` or the standard queue
folders), interrupts each verified runner, stops the configured stack and unloads all
models reported by the local Ollama server. The Ollama endpoint stays available for
future requests. The runner keeps each interrupted task pending and writes its interruption
to the project's `.az` ledger. The snapshot and progress of the operation are stored
in `~/.config/az-agents/session.json` (mode 600).

**Resume all** restores the services that were running, restarts previously active runners
with their saved run flags, and restores each queue's original pause state. Local models
load on demand. If either operation fails partway through, retry the same action to
continue from the snapshot. Supported runners need Linux pidfds for verified signalling.

From the side-by-side runtime in WSL or Linux:

```bash
~/.local/share/az-ai-center/web/current/agents/az-agents.sh stop-all
~/.local/share/az-ai-center/web/current/agents/az-agents.sh resume-all
```

## Settings

- **Interface** controls optional sections, separate section windows, runner and session
  shortcuts, EN/RU, theme and scale. Home and Settings stay available.
- **Roles and scenarios** edits roles with Agent Kit skills and rules, reusable task
  prompts, and response formats. Templates can reference saved roles and formats.
- **Defaults** sets the project's initial folder, the web agent launch permission mode
  (safe by default), and the shared agent order in `az-agents/config`.

Interface and launch defaults use `ui.json`. Roles, templates and formats use `roles.json`.
Both files are private and local to `~/.config/az-agents`.

## Security

- Random token in `~/.config/az-agents/ui-token` (mode 600), created on first start.
- Every request except `GET /api/health` needs the token: `Authorization: Bearer …` or the
  `az_ui` cookie (`HttpOnly`, `SameSite=Strict`) set after opening `/?token=…` once; the token
  is then removed from the address bar.
- The allowed request hosts are `127.0.0.1`, `localhost`, and
  `launcher.az-ai.localhost`, each on the bound port. Changes need the
  `X-AZ-UI: 1` header and a same-origin `Origin`, bodies are limited to 64 KB.
- Strict Content-Security-Policy, `X-Frame-Options: DENY`, `no-store`; settings in
  `~/.config/az-agents/ui.json` (mode 600) are validated against a fixed list.
  The launcher and embedded services use separate `.localhost` hostnames on the same
  site. This preserves ComfyUI's browser origin checks and lets Open WebUI load its
  private chat attachments with its own cookie. The browser does not forward the
  launcher cookie to the service hostname. For embedded views, use the launcher
  shortcut or the browser address from `az-agents ui url`.

## Install, open, remove

From WSL (Windows 11) or Linux, in this repository:

```bash
launcher/web/install.sh                 # install or update
launcher/web/install.sh --uninstall     # remove; the classic window and settings stay
```

- Windows: shortcut **AZ AI Center (new)** on the desktop and in Start. Files in
  `%LOCALAPPDATA%\AZ AI Center New\`. Needs Windows Python 3.10+ (python.org).
- Linux: **AZ AI Center (new)** in the applications menu
  (`~/.local/share/applications/az-ai-center-new.desktop`).
- Browser: `~/.local/share/az-ai-center/web/current/agents/az-agents.sh ui url` prints a
  sign-in link for the running server (`ui ensure` starts it, `ui stop` stops it).

Rollback: `install.sh --uninstall` removes only the new launcher. Updates keep the previous
runtime in `~/.local/share/az-ai-center/web/runtime.*`; to go back, point the `current` link at
it. The classic `%LOCALAPPDATA%\AZ AI Center`, `AZ AI Center.exe`, `launcher.ps1`, the
**AZ AI Center** shortcut and `~/.local/bin/az-agents` are never changed by these scripts.

## Updates

Open **Updates** and click **Check for updates** to fetch the latest stable
GitHub Release from `a-zcare/az-local-ai`. Opening the launcher or the section
only reads the local version inventory. The section displays the installed
version, latest release tag and release notes. A source-only release can supply
notes. An update requires a matching web launcher ZIP and SHA-256 file.

Use **Update** to download and verify the release. The updater tests the
staged launcher and agents in a temporary profile before atomically switching
`current`. On failure the previous installation stays active. To restore any
retained installation, choose it under **Installed versions** and click
**Roll back**. Quit the launcher from the tray and reopen it after either
operation. On Linux and Windows/WSL the selected runtime contains both the
application and bundled `az-agents`. User settings and queues stay in their
original directories.

The bundled CLI returns JSON for these operations. From an installed runtime:

```bash
web="${XDG_DATA_HOME:-$HOME/.local/share}/az-ai-center/web"
export AZ_CENTER_ROOT="$web/current"
bash "$AZ_CENTER_ROOT/agents/az-agents.sh" update list
bash "$AZ_CENTER_ROOT/agents/az-agents.sh" update check
bash "$AZ_CENTER_ROOT/agents/az-agents.sh" update apply v3.0.1
bash "$AZ_CENTER_ROOT/agents/az-agents.sh" update rollback runtime.REPLACE_ME
```

Use the tag and runtime ID returned by the CLI. After a CLI switch, stop the old
server with `python3 "$web/current/launcher/web/server.py" stop` and reopen
the launcher. If the active version predates the **Updates** section, use the
CLI from a retained version with update support or from a current checkout.
For that invocation set `AZ_CENTER_ROOT` to its runtime or checkout directory.

Release maintainers can build the two web update assets from an exact reviewed
revision using `python3 release/package.py --web --revision REVISION --output dist/web`.
Use the same stable release tag as `launcher/web/version.json` at that revision.
Keep the generated ZIP and its `.sha256` file together. The updater checks
the archive against this SHA-256 over HTTPS.

## Doctor

**Doctor** runs read-only checks and lists each result with a plain explanation. The same
logic is available as JSON from the CLI:

```bash
az-agents doctor check                    # all checks; --group NAME for one group
az-agents doctor fix chmod-settings       # safe fix
az-agents doctor fix start-runner:az-runner --confirmed   # risky fix, needs --confirmed
az-agents doctor report                   # ZIP in ~/.local/state/az-agents/doctor-reports/
```

| Group | What is checked |
| --- | --- |
| System | WSL 2 and the distribution, free space on WSL/Linux and `C:`, RAM, NVIDIA VRAM |
| Tools | `git`, `gh`, `python3`, `tmux` |
| Sign-in | Claude, Codex and GitHub CLI |
| Ollama | service running, at least one model |
| Services | health of running stack services (a port that answers wrongly) |
| Runner | running, a second process for the same queue, long or interrupted tasks, failed tasks, holds, log size |
| Task files | unreadable files, missing `REPO`/`OUTPUT`/`VERIFY`, unknown `AGENT`, `REQUIRES` paths, unknown names, cycles |
| Settings | `agents.json`, `ui.json`, `secrets.env`, `config` are `600` and the folder `700`; JSON readable |
| Shortcuts | `AZ AI Center (new)` app folder, venv and Start menu entry (Windows) or `.desktop` file (Linux); classic EXE presence |
| Version | installed version and retained versions (no network; use **Updates** to check releases) |
| Agent Kit | sources present, licensed and pinned |

Fixes:

- **Run at once (safe):** settings permissions (`chmod 600`/`700`, never through links or
  files of other users), start Ollama (`az-agents stack only-ollama`).
- **Confirm first (shows the command):** start a stopped runner in tmux, stop a second
  runner process for the same queue (`kill -TERM PID`; the process holding the queue lock is
  kept), reinstall shortcuts (runs `install.sh` in a visible terminal).
- Other problems open the section that fixes them.

Every fix runs a fresh check first; a fix that is no longer needed returns `already-ok`
and changes nothing. Doctor never changes the classic AZ AI Center.

**Save report** writes `az-doctor-DATE.zip` (mode `600`) with the check results, versions,
setting file modes, `ui.json`/`agents.json`, status, runner queue lists and the last lines
of recent runner logs. `secrets.env` is never included. Known secret values, key and token
formats, `KEY=`/`"token":` values, URL credentials and email addresses are masked.

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_web_launcher.py'          # API, token, 127.0.0.1, install/uninstall
python3 -m unittest discover -s tests -p 'test_doctor.py'                # Doctor checks on fixtures, fixes, report masking
python3 tests/web_smoke.py --out /tmp/az-web-smoke   # Playwright + Chromium (separate venv)
```

### Interface and accessibility / Интерфейс и доступность

The navigation rail can be collapsed with the button next to AZ AI Center. Every
section stays available by keyboard, including the separate-window shortcuts.
The status strip shows details on hover and focus. Home summarizes available
services and agents, links to frequent next steps, and shows status changes
observed since the window opened. Services has the detailed status and port
table. Use **Open separately** to work directly in Open WebUI or ComfyUI.

Кнопка рядом с AZ AI Center сворачивает меню. Разделы и кнопки отдельных окон
доступны с клавиатуры. Подробности в полосе статусов появляются при наведении
или фокусе. Главная показывает готовые сервисы и агенты, переходы к частым
действиям и изменения статусов с момента открытия окна. Таблица статусов и
портов находится в разделе «Сервисы». Кнопка **Открыть отдельно** открывает
Open WebUI или ComfyUI в отдельном окне.

The CSS tokens use a 4 px unit at 100% scale, a 15 px text baseline, neutral
surfaces, a violet accent, and semantic status colors. Keep text and controls
on the same tokens in both themes. The launcher uses local SVG icons and
native confirmation dialogs. The browser smoke command is
`python tests/web_smoke.py --out DIR` with Playwright and Chromium installed.


## Setup

Open **AZ AI Center (new) → Setup** on Linux or Windows. The first available check or action is based on the current state of the machine. Review the exact command and confirm it to open a visible terminal. Use **Check** when the terminal finishes. Windows asks for a separate confirmation before requesting administrator access. Restart Windows if prompted, then reopen **Setup**.

On a fresh Windows machine, prepare WSL before starting the WSL-hosted launcher. From the source checkout, run `powershell -File installer/bootstrap.ps1 -InstallWSL` in a visible Windows PowerShell terminal. It shows `wsl --install -d Ubuntu` and asks for confirmation. After a requested restart, rerun the same command. Once WSL 2 is ready, run `bash launcher/web/install.sh` from the checkout in Ubuntu to open the full checklist.

The CLI returns JSON. `az-agents setup check` reads the current status. `az-agents setup install STEP` and `az-agents setup connect STEP` display the plan. From a visible terminal, repeat the command with `--confirm APPROVAL` using the approval value in the plan. For WSL, also pass `--admin-restart` to confirm elevation and a possible restart. The launcher uses its private copy of `az-agents`, which can also be called with `AZ_CENTER_ROOT` set to the source checkout.

Linux uses the local package manager for system packages. The automated Docker and VS Code repository steps target Ubuntu and Debian. On other distributions, use the linked vendor instructions. Gemma 3 is optional. The wizard shows its full download estimate and the Ollama model store before confirmation. Account sign-in uses the provider's own CLI and existing account.

## Backups

The feature starts disabled on both Linux and Windows (WSL2). The launcher server
checks the last attempted slot every 30 seconds. A failed scheduled attempt is
reported once and can be retried with **Back up now**. The latest result persists
across server restarts.

Backup and recovery work locally. A GitHub snapshot reads the repositories owned
by the account currently signed in to GitHub CLI. Git LFS objects, issues and
release assets are outside the Git mirror. With secrets excluded, known credential
files are skipped, known credentials in settings and logs are masked, and Gitleaks
checks staged files and Git history before a copy is published. Filtered folder
copies include UTF-8 files up to 32 MiB. Folder snapshots skip symlinks, special
files and `.git` internals. A scan finding stops the snapshot. Scanners detect
known patterns and cannot certify that arbitrary data is free of secrets.
Backups are stored as ordinary files. Protect their destination, especially when
**Include secrets** is enabled.

Verify a copy from the launcher before using it. Recovery verifies SHA-256 and
each Git bundle and writes to a fresh directory. Select a new target if that
directory already exists. Review recovered files before copying individual
settings or tasks back into use. To recover a Git worktree from a bundle, use
`git clone /path/to/recovered/data/github/OWNER/REPO.bundle /path/to/new-worktree`.
The mirror under the same path as `REPO.git` preserves the repository's refs.

The JSON CLI accepts the full settings object on stdin for `configure`. Read the
initial object with `az-agents backup list` and update its `settings` object. Add
`"confirm_secrets": true` when enabling secret inclusion.

```sh
az-agents backup list
az-agents backup status
az-agents backup configure < backup-settings.json
az-agents backup run
jq -n --arg id "$snapshot" '{id:$id}' | az-agents backup verify
jq -n --arg id "$snapshot" --arg dest "$recovery" '{id:$id,destination:$dest}' | az-agents backup restore
printf '%s\n' '{"confirmed":true}' | az-agents backup prune
```

## Profiles

Enable **Profiles** to use the top-bar switcher. The first selected profile is
**Minimal**, with the Runner and no automatic service or model startup. **Work**
prioritizes Claude and Codex and starts Qdrant and SearXNG. **Cloud only** starts
no services or models and disables local agents for future tasks. **Local AI**
prioritizes Qwen, starts Ollama and Qdrant and requests a warm-up of installed
`qwen3.5:9b`. Existing registry, role, authorization and per-task choices
continue to apply. A profile's order gives listed agents priority over the other
eligible agents.

Create a profile from scratch or copy any profile. Edit the copy to pick services,
installed Ollama models, agent order, local AI and visible sections. Globally
disabled sections remain hidden. Home, Settings and Profiles stay accessible.
Deleting the active custom profile selects Minimal. Turning profiles off restores
the base settings and remembers the previous selection.

Activation starts available components. The launcher uses existing local
installations and Compose images, and leaves running services and Runner tasks
in place. It defers model warm-up while a Runner owns its queue or another model
operation is in progress, and when unrelated models are resident in Ollama.
Missing components and deferred model starts are reported with the switch result.
Once ready, use **Start profile components** to retry. Restarting the launcher
restores the selection without repeating the startup actions.

The CLI accepts JSON on stdin and prints JSON. `list` returns the current revision,
profile IDs and supported values. Use the revision from the read for edits and
deletion. Profile configuration lives in `~/.config/az-agents/profiles.json`
(or the corresponding XDG directory).

```sh
az-agents profile list --json
printf '%s\n' '{"enabled":true}' | az-agents profile enable
printf '%s\n' '{"id":"cloud"}' | az-agents profile switch
printf '%s\n' '{"id":"cloud","name":"Cloud development"}' | az-agents profile copy
az-agents profile create < profile-create.json  # {"profile":{"name":...,"services":[],"models":[],"order":[],"local_ai":false,"sections":[]}}
az-agents profile edit < profile-edit.json      # {"id":...,"revision":...,"profile":{...}}
az-agents profile delete < profile-delete.json  # {"id":...,"revision":...}
printf '%s\n' '{"enabled":false}' | az-agents profile enable
```

Settings initializes the task library with ten roles, six response formats and
five templates in English and Russian. Runner tasks and scenario stages can use
the library alongside the executor registry. **Reset to defaults** restores
the built-in entries and keeps personal entries.

Setup checks both Agent Kit skill directories and lists the differing files.
For recognized older versions, **Update (with backup)** reviews the pinned
update before opening a terminal and preserves the replaced files in
`~/.agents/skills.backup-*` and `~/.claude/skills.backup-*`. For rollback,
restore the saved `SKILL.md` files from the timestamped directories. Back up
any subsequent edits first. Unrecognized or linked skill files are preserved.
