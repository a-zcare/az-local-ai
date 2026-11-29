# Troubleshooting

- **Setup stops after enabling WSL** — restart Windows and sign in with the same account. If setup does not reopen, open the extracted installer again and select Install / Resume. If Store WSL is unavailable, check the Windows optional features, virtualization and organizational restrictions.
- **Setup cannot reach an Ubuntu or runtime source** — check HTTPS proxy access. The installer keeps partial downloads where it supports resuming. Errors and elapsed time appear in the setup window. The detailed logs are in `%LOCALAPPDATA%\LocalAICenter-Alpha\logs`.
- **Browser opens an unavailable service** — check Status and Logs. WSL localhost forwarding must be available. Close any Windows program that occupied a previously allocated port after installation, then retry.
- **Search returns an upstream error** — try the SearXNG UI. Individual search engines may rate-limit or reject requests from the current network.
- **ComfyUI runs out of memory** — use an image model and a smaller workflow. Wan is experimental. Installing ComfyUI does not download SDXL or Wan automatically.
- **AI Teacher clone fails** — select a local Git checkout visible to Windows, such as one on a local drive. The named upstream repository can require authorized access.
- **Continue fails to start** — install the desktop version of VS Code. Check its Marketplace access. The extension and config are under the alpha installation's Windows state directory.

- **WSL reports `UtilAcceptVsock … accept4 failed 110`** — launch setup again directly from Windows. The launcher retries recognized transport failures up to three times for repeatable operations. Snapshot writes and video submissions run once. Setup leaves its pending request and Linux provisioning checkpoints in place. A persistent failure can require repairing WSL from Windows. Avoid restarting other distributions from this product's installer. [Microsoft WSL issue #13864](https://github.com/microsoft/WSL/issues/13864)
- **Ollama lists the NVIDIA GPU but generation fails** — check Launcher Status for the effective mode. Auto switches to CPU when the GPU probe fails. GPU mode reports the error with its output. Use the Windows NVIDIA driver for WSL CUDA. [NVIDIA CUDA on WSL](https://docs.nvidia.com/cuda/wsl-user-guide/)

## Document indexing and audio

- If a document answers without a source or indexing fails, check the file processing status in Open WebUI. In Standard, verify that Qdrant answers on the allocated loopback port and that Model Manager lists `bge-m3:latest`. An empty document cannot produce searchable chunks.
- Voice HTTP 503 indicates a missing component, a verified asset that failed to load, or another backend error. Check the Voice Studio service log. HTTP 504 means synthesis or the initial download exceeded its timeout. On an upgraded installation, rerun the installer with the same directories to provision build 3's CPU-only dependency.
- If Silero reports a cached asset checksum mismatch, remove only the file named in the service log and retry with network access.

## Codex Qwen tools

An error reporting a 4,096-token Ollama context after a program-only update means the old Compose settings are still active. Rerun setup with the same directories and restart Ollama. The smallest Qwen model can produce invalid tool arguments or malformed code. For a basic terminal probe, use a short task and a non-interactive command in a scratch workspace. Keep the workspace-write sandbox active.
