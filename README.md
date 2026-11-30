# Local AI Center

Local AI Center installs a selectable stack of local AI tools on Windows 11 x64 with WSL2. Version **v0.1.0-alpha build 3** uses its own Ubuntu 24.04 distribution, runtime data directory and fixed-per-installation ports.

[Русский](README.ru.md) · [Installation](INSTALL.md) · [FAQ](FAQ.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Security](SECURITY.md)

Download the installer ZIP and SHA256 file, verify the checksum, extract the archive and double-click **Install-LocalAI.cmd**. Choose a profile and adjust its components before installing.

| Profile | Main components |
| --- | --- |
| Lite | Ollama and Open WebUI |
| Standard | Lite, SearXNG and Qdrant |
| Developer | Standard, both Codex modes, Aider, Continue, Playwright, LiteLLM and MCP |
| Creative | Standard, ComfyUI, Whisper, Silero and Kokoro |
| Full | Developer and Creative, plus n8n, PaddleOCR and Docling |
| Custom | Select components individually |

[AZ Agent Kit](https://github.com/a-zcare/az-agent-kit) can be added to any profile via **AI Teacher**. Select a local Git checkout in setup. Access to the checkout is required when cloning a private source. Codex GPT uses official OpenAI sign-in. Codex Qwen uses the local Ollama Responses API in a separate Codex home.

Ollama supports Auto, GPU and CPU modes. Auto verifies NVIDIA CUDA inference in WSL2 and falls back to CPU if it fails. AMD and Intel graphics are displayed and use CPU inference in this release. ComfyUI can use an available WSL CUDA device. Video generation is experimental and requires the Wan model pack. See the [installation guide](INSTALL.md) and [release readiness report](RELEASE_READINESS.md) for the verified scope.

## Build from source

Run `python3 release/package.py` in a Git checkout. The build reads only committed files from HEAD and records their hashes in the installer manifest. Use `--revision <commit>` to reproduce a particular archive.
