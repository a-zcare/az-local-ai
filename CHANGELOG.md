# Changelog

## Unreleased

- Added `az-agents kit` to run the AZ Agent Kit engine (routing, context budgets,
  profiles, providers, memory, evaluation) from an explicitly configured local
  checkout. Fetched skill sources are never executed.

- Added the bilingual built-in task library and reset in Settings. Runner tasks
  and scenario stages can use saved roles and formats with explicit control labels.
- Folder selection in UI automation records the action without opening a desktop dialog.
- Setup distinguishes missing, outdated and changed Agent Kit skills, previews
  the differences, and backs up recognized older skills before updating them.

- Added native Linux installation via apt or dnf, a WebKitGTK desktop window,
  a Linux application shortcut and AppIndicator tray, and opt-in systemd user
  startup. Browser-only installation and the loopback CLI work without a
  desktop session.

- Added local stdio MCP for Claude Code and Codex, with registration from
  Accounts and a bundled Agent Kit skill. Added JSON task, schedule and
  decision commands, plus Schedule and Decisions in the web launcher.
  The Runner queues one-time and recurring tasks and resumes tasks after
  an answer is recorded in the project's DECISIONS.md.

- Added opt-in web launcher profiles with a top-bar switcher and JSON CLI.
  Profiles select startup components, local AI, agent order and visible sections.
  Switching leaves running tasks and services in place.

- Added opt-in local backups in the web launcher and `az-agents backup`. Choose
  GitHub mirrors and bundles, az-agents settings, queues and logs, and selected
  folders. Backups support manual and scheduled runs, retention, SHA-256 and
  bundle verification, and recovery into a new directory. Including secrets
  requires confirmation.

- Added **Doctor** to the web launcher and `az-agents doctor check|fix|report` (JSON).
  It checks WSL, disks, RAM/VRAM, tools, sign-in, Ollama, services, runners, task
  files, settings permissions, shortcuts, version and Agent Kit sources, explains each
  problem and offers a fix. Safe fixes run at once, risky ones need confirmation and
  show the command. Fixes are idempotent. Support reports mask keys, tokens and email.

- Added manual GitHub Release checks and release notes in **Updates** for the
  web launcher. Checksummed update ZIPs are staged and tested before activation.
  Rollback restores the selected app and bundled agents while preserving settings.

- Added Models to the web launcher, with local Ollama inventory, disk and VRAM,
  download previews and progress, Hugging Face links, GGUF import, confirmed
  removal and a shared Qwen AUTO default.

- Added a shared agent registry for Runner and interactive AUTO, with model selection,
  fallback order, cooldown, attempt limits, custom command adapters and paid Codex API
  adapters. Paid API use is opt-in, including an explicit gate for critical tasks.
- Added an opt-in safety instruction for local text models.

- Added Accounts for CLI sign-in, GitHub scopes, local Ollama models, and masked
  API key management. Configured runner adapters receive their key via the environment.

- Expanded Task queues with per-runner controls, live logs, observed timing and quota events,
  reported API costs, task file previews, reusable templates, plan confirmation and scenario editing.

- Preview of the new web launcher "AZ AI Center (new)" (step 18a1): local server on 127.0.0.1 with a token, pywebview window and tray, live status bar, section menu, English and Russian, themes and scale. Installed next to the classic window, which stays unchanged.
- Added `az-agents status --json`, `az-agents runner pause|resume` and `az-agents ui …`.

## 3.0.0

- Added a Windows 11 / WSL2 installer for AZ AI Center, with per-distribution shortcuts, updates and uninstall.
- Added portable controls for optional local AI services and private, locally generated stack keys.
- Added status and sign-in checks for Claude Code and Codex, with AUTO routing, queue controls and Agent Kit sources in the launcher.
- Added English and Russian setup guides and a checksummed installer source ZIP.

## v0.1.0-alpha · build 3

- Set Ollama to one resident model and one parallel request slot with an 8,192-token context for local Codex.
- Switched TTS to CPU PyTorch, pinned Kokoro assets and enabled checksum-verified Silero Aidar synthesis for Russian.
- Added a WebUI document indexing and retrieval probe and a Codex file and terminal acceptance probe.
- Added the build number to the installer's ZIP name and pinned GitHub Actions and made Windows CI verify the ZIP built by Linux CI.
- Protected existing backup files from deletion when another operation owns the same destination.
- Expanded the Windows VM scenario to cover snapshot restore, local upgrade and rollback.

## v0.1.0-alpha · build 2

- Added Ollama NVIDIA CUDA provisioning, inference-based validation and CPU fallback.
- Added bounded WSL transport retries and interrupted provisioning recovery.
- Verified AI Teacher discovery through Codex app-server and added functional release probes.
- Added opt-in update checks, verified ZIP activation and program rollback.

## v0.1.0-alpha · build 1

- Added Windows WinForms setup and launcher with a dedicated Ubuntu 24.04 WSL2 runtime, selectable profiles and resume checkpoints.
- Added per-installation Docker Compose, dynamic loopback ports, model selection and verified visual model downloads.
- Added separate local and cloud Codex entry points, local AI Teacher checkout support and an isolated Continue configuration.
- Added same-installation snapshots and reproducible ZIP packaging.
