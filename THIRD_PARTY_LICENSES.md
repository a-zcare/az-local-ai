# Third-party software

Components and model weights are fetched from their publishers at installation or model-download time. Their licenses apply independently of the Local AI Center MIT license. Check the pinned revision or package's license and the terms for the model variant you download.

| Component | Upstream terms |
| --- | --- |
| Ubuntu and installed Debian packages | [Ubuntu licensing](https://ubuntu.com/legal/intellectual-property-policy) and installed package copyright files |
| Docker Engine / Compose | [Moby](https://github.com/moby/moby/blob/master/LICENSE), [Compose](https://github.com/docker/compose/blob/main/LICENSE) |
| Ollama / Qwen3 / BGE-M3 | [Ollama](https://github.com/ollama/ollama/blob/main/LICENSE), Qwen3 Apache-2.0 ([1.7B](https://huggingface.co/Qwen/Qwen3-1.7B), [4B](https://huggingface.co/Qwen/Qwen3-4B), [8B](https://huggingface.co/Qwen/Qwen3-8B)), [BGE-M3 MIT](https://huggingface.co/BAAI/bge-m3) |
| Open WebUI | [Open WebUI License](https://github.com/open-webui/open-webui/blob/926f826eaef6179c092a936eede6c7363e425975/LICENSE) |
| Qdrant / SearXNG / n8n | [Qdrant](https://github.com/qdrant/qdrant/blob/master/LICENSE), [SearXNG](https://github.com/searxng/searxng/blob/master/LICENSE), [n8n](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) |
| ComfyUI and custom nodes | [ComfyUI](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE) and the licenses in each repository referenced in `configs/comfyui-versions.lock.json` |
| SDXL / Wan | [SDXL Open RAIL++-M](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/462165984030d82259a11f4367a4eed129e94a7b/LICENSE.md), [Wan 2.1 Apache-2.0](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/tree/d6258323e18f14c60d37899da97ca555f3118259) |
| Codex / Aider / Continue / Playwright | [Codex](https://github.com/openai/codex/blob/main/LICENSE), [Aider](https://github.com/Aider-AI/aider/blob/main/LICENSE.txt), [Continue](https://github.com/continuedev/continue/blob/main/LICENSE), [Playwright](https://github.com/microsoft/playwright-python/blob/main/LICENSE) |
| LiteLLM / MCP | [LiteLLM](https://github.com/BerriAI/litellm/blob/main/LICENSE), [MCPO](https://github.com/open-webui/mcpo/blob/main/LICENSE), [MCP servers](https://github.com/modelcontextprotocol/servers/blob/main/LICENSE) |
| Voice and documents | [Whisper](https://github.com/openai/whisper/blob/main/LICENSE), [Silero v4 Russian (CC BY-NC 4.0)](https://github.com/snakers4/silero-models/blob/e382298387332f2bf461fe6eadfde99104611b0c/LICENSE), [Kokoro 82M (Apache-2.0)](https://huggingface.co/hexgrad/Kokoro-82M/tree/f3ff3571791e39611d31c381e3a41a3af07b4987), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE), [Docling](https://github.com/docling-project/docling/blob/main/LICENSE) |

| Runtime dependency | Upstream terms |
| --- | --- |
| Node.js and bundled npm | [Node.js](https://github.com/nodejs/node/blob/v24.15.0/LICENSE), [npm CLI](https://github.com/npm/cli/blob/latest/LICENSE) |
| uv | [MIT](https://github.com/astral-sh/uv/blob/main/LICENSE-MIT) or [Apache 2.0](https://github.com/astral-sh/uv/blob/main/LICENSE-APACHE) |
| NVIDIA Container Toolkit and Windows driver | [Container Toolkit](https://github.com/NVIDIA/nvidia-container-toolkit/blob/main/LICENSE), [NVIDIA software license agreements](https://www.nvidia.com/en-us/drivers/nvidia-license/) |
| Visual Studio Code | [Microsoft product license](https://code.visualstudio.com/license) and [Marketplace terms](https://aka.ms/vsmarketplace-ToU) |
| FastAPI, Uvicorn and multipart parser | [FastAPI](https://github.com/fastapi/fastapi/blob/master/LICENSE), [Uvicorn](https://github.com/Kludex/uvicorn/blob/master/LICENSE.md), [python-multipart](https://github.com/Kludex/python-multipart/blob/master/LICENSE.txt) |
| spaCy English pipeline 3.8.0 | [Official model release](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0), [spaCy license](https://github.com/explosion/spaCy/blob/master/LICENSE) |
| PyTorch CPU wheel | [BSD-3-Clause and bundled notices](https://github.com/pytorch/pytorch/blob/v2.15.0/LICENSE) |
| Web launcher window and tray (Windows and native Linux) | [pywebview BSD-3-Clause](https://github.com/r0x0r/pywebview/blob/master/LICENSE) with [pythonnet MIT](https://github.com/pythonnet/pythonnet/blob/master/LICENSE), clr_loader MIT, [bottle MIT](https://github.com/bottlepy/bottle/blob/master/LICENSE), proxy_tools MIT; [pystray LGPL-3.0](https://github.com/moses-palmer/pystray/blob/master/COPYING.LGPL) used unmodified as a library; [Pillow MIT-CMU](https://github.com/python-pillow/Pillow/blob/main/LICENSE); Microsoft Edge WebView2 Runtime from Windows. On Linux, [PyGObject LGPL-2.1-or-later](https://gitlab.gnome.org/GNOME/pygobject), [WebKitGTK LGPL/BSD](https://webkitgtk.org/) and [Ayatana AppIndicator GPL/LGPL](https://github.com/AyatanaIndicators/libayatana-appindicator) are installed separately by the system package manager and are not bundled in the release ZIP. |
| FFmpeg and eSpeak NG | [FFmpeg legal](https://ffmpeg.org/legal.html), [eSpeak NG](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) |

[AZ Agent Kit](https://github.com/a-zcare/az-agent-kit) is optional. Its authorized checkout supplies its own MIT license and upstream notices. This ZIP excludes the checkout, NVIDIA binaries, container images, model weights and dependency environments.

- Leave Open WebUI branding intact under its upstream license.
- Silero v4 Russian is licensed for noncommercial use under CC BY-NC 4.0. The downloaded model comes from Silero. The installer verifies its package before loading it. For commercial speech synthesis, select a separately licensed voice.
- The SDXL Base weights carry use restrictions in the Open RAIL++-M license. The Wan pack is optional and remains experimental.
