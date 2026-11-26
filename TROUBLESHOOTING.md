# Troubleshooting

- **Setup stops after enabling WSL** — restart Windows and sign in with the same account. If setup does not reopen, open the extracted installer again and select Install / Resume. If Store WSL is unavailable, check the Windows optional features, virtualization and organizational restrictions.
- **Setup cannot reach an Ubuntu or runtime source** — check HTTPS proxy access. The installer keeps partial downloads where it supports resuming. Errors and elapsed time appear in the setup window. The detailed logs are in `%LOCALAPPDATA%\LocalAICenter-Alpha\logs`.
- **Browser opens an unavailable service** — check Status and Logs. WSL localhost forwarding must be available. Close any Windows program that occupied a previously allocated port after installation, then retry.
- **Search returns an upstream error** — try the SearXNG UI. Individual search engines may rate-limit or reject requests from the current network.
- **ComfyUI runs out of memory** — use an image model and a smaller workflow. Wan is experimental. Installing ComfyUI does not download SDXL or Wan automatically.
- **AI Teacher clone fails** — select a local Git checkout visible to Windows, such as one on a local drive. The named upstream repository can require authorized access.
- **Continue fails to start** — install the desktop version of VS Code. Check its Marketplace access. The extension and config are under the alpha installation's Windows state directory.
