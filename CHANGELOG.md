# Changelog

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
