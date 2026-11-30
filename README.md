# AZ AI Center 3.0

A Windows desktop launcher for Claude Code, Codex and optional local Qwen via Ollama. Use it to open coding agents in a project, switch agents when a quota is reached, manage a persistent task queue and launch local AI services.

[Русский](README.ru.md) · [Download v3.0.0](https://github.com/a-zcare/az-local-ai/releases/tag/v3.0.0) · [Changelog](CHANGELOG.md) · [Licenses](THIRD_PARTY_LICENSES.md)

![AZ AI Center 3.0 showing service controls, agent buttons and queue status in a test session](docs/az-ai-center-3.png)

## First-time setup

Open **AZ AI Center (new) → Setup** to check dependencies, review the exact commands, and confirm each installation or sign-in in a visible terminal. Use **Check** after each operation. After restarting Windows, reopen **Setup**. It detects the installed tools and shows the next required step. [Web launcher setup](launcher/web/README.md#setup)

## Install

Use Windows 11 with WSL2, Windows PowerShell interop, Git, Python 3.10+ and tmux. To set up WSL, run `wsl --install` in Windows PowerShell. Inside Ubuntu or Debian, install prerequisites with `sudo apt update && sudo apt install -y git python3 tmux`. [WSL setup](https://learn.microsoft.com/windows/wsl/install)

Run this one command **inside your chosen WSL2 distribution**:

```bash
git clone --branch v3.0.0 --depth 1 https://github.com/a-zcare/az-local-ai.git "$HOME/az-ai-center-src" && bash "$HOME/az-ai-center-src/install.sh"
```

You can also download the installer source ZIP and its SHA256 file from the release. Run `sha256sum -c AZ-AI-Center-v3.0.0-source.zip.sha256` alongside the ZIP, extract it and run `bash install.sh` from the extracted directory in WSL. Use `bash install.sh --check` to check requirements before installation.

The installer builds the Windows EXE and creates shortcuts on the Desktop and in Start. Open **AZ AI Center** from a shortcut or double-click `%LOCALAPPDATA%\AZ AI Center\AZ AI Center.exe` in Explorer outside the agent sandbox. It uses the WSL distribution where you ran setup. For immediate CLI use in the current shell, run `export PATH="$HOME/.local/bin:$PATH"`.

## First run and agents

1. Install one or both cloud CLIs inside WSL and sign in. For Claude Code, run `curl -fsSL https://claude.ai/install.sh | bash` and `claude auth login`. For Codex with Node.js/npm, run `npm install -g @openai/codex` and `codex login`. [Claude Code setup](https://code.claude.com/docs/en/setup) · [Codex CLI](https://developers.openai.com/codex/cli)
2. Open **Auth and limits** or run `az-agents auth`. Choose a project with **Folder…** and select a provider or **AUTO**.
3. Keep **Full rights** off for normal use. Enable **Allow Qwen for this task** only for tasks you want to route to the local model.

AUTO uses the order set under **Agent settings**, initially Claude, Codex, then Qwen when enabled and available. It records quota, authentication and network holds in the runner state and hands off through the project's `.az/HANDOFF.md`. `az-agents limits` shows the locally known state and retry time. It may show an unknown state before the first attempt and provider sites can show additional quota details.

## Queue and Agent Kit

**Queue and logs** opens the tmux runner, shows status and logs, and lets you pause, resume or retry. The installer creates `~/az-runner` with pending, done, failed, logs and state directories. Follow the task format in the runner guide. Start with **Start / attach** and use **Pause after active attempt** when you want the current attempt to finish. [Queue and CLI reference](agents/README.md)

**AI Skills / Agent Kit** can add Git sources and local folders, choose skills per project and manage your own skills. Git sources are pinned and checked for a license. Review source instructions before applying them to a project. [Agent Kit](https://github.com/a-zcare/az-agent-kit) · [Source management](agents/README.md#ai-skills--agent-kit)

## Local AI stack (optional)

Cloud agents can run without local AI. For Qwen, install and start Ollama in the same WSL distribution, run `ollama pull qwen3.5:9b`, then enable **Local AI** and use **Codex Qwen** or opt into local AUTO. This path also requires the Codex CLI. [Ollama on Linux](https://docs.ollama.com/linux)

- For Open WebUI, n8n, SearXNG and Qdrant, install Linux Docker Engine with Compose v2 in WSL and verify `docker info` as your regular user. Run `az-agents stack init`, then use the service buttons. The Compose network for Open WebUI uses the Linux host to reach Ollama and binds the UI to loopback. [Docker Engine setup](https://docs.docker.com/engine/install/ubuntu/)
- For LiteLLM and MCP on Ubuntu/Debian, install `python3-venv`. With the default stack directory, run `cd ~/local-ai && python3 -m venv tools-env`. For LiteLLM run `tools-env/bin/pip install 'litellm[proxy]'`. For MCP run `tools-env/bin/pip install mcpo mcp-server-time`. The example MCP tool reports time. Use the corresponding service button to start it. [LiteLLM](https://github.com/BerriAI/litellm) · [MCPO](https://github.com/open-webui/mcpo)
- For ComfyUI, follow upstream's manual Linux installation under `~/local-ai/ComfyUI` and put its Python environment at `ComfyUI/.venv`. Download a supported model separately. Open **ComfyUI - Images**. [ComfyUI manual installation](https://docs.comfy.org/installation/manual_install)

The default stack directory is `~/local-ai`. To change it for both CLI and GUI, set `AZ_STACK_DIR="$HOME/my-local-stack"` in `~/.config/az-agents/config` (or under your `XDG_CONFIG_HOME`) before running init. Use that directory for the manual component steps too. Initialization writes local keys to private files and exits if the target contains files. An existing compatible Compose stack can be used as-is. Keep the services on loopback and back up the keys with your data.

The legacy **Install-LocalAI.cmd** is for the 0.1.0-alpha stack with its own WSL distribution. Its profiles and update tooling are covered in the [legacy installation guide](INSTALL.md). Install the 3.0 launcher using the steps above.

**Preview: AZ AI Center (new).** A web launcher for Windows and Linux is available in [launcher/web](launcher/web/README.md). It installs next to the classic window with `launcher/web/install.sh` and does not change it.

Open **Updates → Check for updates** to compare versions and read the latest GitHub
Release notes. If a newer release has a web launcher ZIP and SHA-256 file,
**Update** verifies it before switching versions. Select an installed version
and use **Roll back** to restore the app and bundled agents. Both actions
keep your settings and take effect when you reopen the launcher. [Updates and rollback](launcher/web/README.md#updates)

Open **Doctor** when something does not work. It checks WSL, disk space, memory and
video memory, tools, sign-in, Ollama, stack services, runners, task files, settings
permissions, shortcuts, the version and Agent Kit sources. Each problem explains why it
matters. Safe fixes run with **Fix**; risky ones show the command and ask first.
**Save report** writes a ZIP for support with keys, tokens and email addresses masked.
[Doctor](launcher/web/README.md#doctor)


## Accounts in the web launcher

Open **Accounts** to check CLI sign-in, GitHub token scopes, local Ollama models and API key
configuration. Sign-in and sign-out open a terminal in the same WSL distribution or Linux
session. [Credential storage and provider setup](launcher/web/README.md#accounts)

## Agents in the web launcher

Open **Agents** to enable executors, choose models and set fallback order, cooldown
and attempt limits. The registry is shared by Runner and `az-agents auto`.
DeepSeek is paid and starts disabled. Set a spending limit with the provider,
add its key in **Accounts**, then choose a model and enable it in **Agents**.
Critical tasks require explicit permission to use paid agents. [Agent registry and local safe mode](launcher/web/README.md#agents)

## Runner in the web launcher

Open **Task queues** to see the available runners, control one queue, follow its log and
inspect observed timing and quota events. **New task** previews the Markdown before adding
it to `pending/`. **Plans** and **Scenarios** preview work before it is queued. You can detach
the section from the sidebar. [Runner controls, configuration and data sources](launcher/web/README.md#runner)

## Models in the web launcher

Open **Models** in **AZ AI Center (new)** to see the local Ollama catalog, free disk
space and available VRAM. Check the size before installing a library model, a
Hugging Face GGUF model or a GGUF file from Windows, WSL or Linux. Models can be
removed with confirmation or selected as the Qwen AUTO default. [Models guide](launcher/web/README.md#models)

## Update or remove

Close AZ AI Center from its tray menu. Run `bash install.sh` from the verified release you want to install. Existing agent settings, skills, queue, Windows settings and optional stack data are kept. To roll back, rerun the previous release installer. Windows program files are also backed up in the app directory on update.

Run `az-agents uninstall` in WSL, or run `bash install.sh --uninstall` from the installation source. This removes the installed CLI, Windows program files and matching shortcuts. Configuration, the queue and its scripts, logs, the source checkout and stack data stay on disk.

## FAQ

- **A service button asks for setup.** Install that component in the selected WSL distribution and follow the command or link in the dialog. **System Status** and **Server Logs** show diagnostics.
- **The window fails to start.** Close any running copy, rerun the installer from the intended WSL2 distribution and open the EXE using Windows Explorer.
- **The agent says it needs sign-in or is on hold.** Run `az-agents auth` in WSL and use the provider's sign-in command if needed. A quota hold clears according to the runner's retry state.
- **Which versions are supported?** The 3.0 desktop launcher runs on Windows 11 with WSL2. WSL1 and standalone Linux desktop launch are outside this release. Optional services use fixed localhost ports and require their upstream runtimes.

## Backups in the web launcher

Open **Backups** to opt in. Choose your own GitHub repositories, az-agents settings,
task queues and logs, or selected folders. The default destination is
`Desktop/AZ-Backups`. Choose manual, daily or weekly runs and the number of copies
to keep. The local launcher server runs the schedule in local time and shows the
latest success or error. A daily or weekly run can catch up later on its scheduled
day while the server is running.

GitHub copies need `git` and an authenticated `gh` account with read access to the
repositories. Copies include a Git mirror and a standalone bundle for repositories
with refs. Filtered backups require `gitleaks` on the launcher server's PATH.
The **Include secrets** checkbox requires explicit confirmation. It can save keys
and tokens in plain text, so check the destination's sharing and sync settings.
[Backup and recovery commands](launcher/web/README.md#backups)

## Profiles in the web launcher

Profiles are off by default. Enable them in **Profiles** to start with **Minimal**.
Switch from the top bar and see the current profile in the status strip. Create a
profile or copy a preset to choose services, installed Ollama models, agent order,
local AI and visible sections. Switching applies to future work and leaves running
Runner tasks and services in place. [Profile presets and CLI](launcher/web/README.md#profiles)
