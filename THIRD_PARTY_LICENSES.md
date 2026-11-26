# Third-party software

Components and model weights are fetched from their publishers at installation or model-download time. Their licenses apply independently of the Local AI Center MIT license. Check the pinned revision or package's license and the terms for the model variant you download.

| Component | Upstream terms |
| --- | --- |
| Ubuntu and installed Debian packages | [Ubuntu licensing](https://ubuntu.com/legal/intellectual-property-policy) and installed package copyright files |
| Docker Engine / Compose | [Moby](https://github.com/moby/moby/blob/master/LICENSE), [Compose](https://github.com/docker/compose/blob/main/LICENSE) |
| Ollama / Qwen3 / BGE-M3 | [Ollama](https://github.com/ollama/ollama/blob/main/LICENSE), [Qwen3](https://huggingface.co/Qwen/Qwen3-4B), [BGE-M3](https://huggingface.co/BAAI/bge-m3) |
| Open WebUI | [Open WebUI License](https://github.com/open-webui/open-webui/blob/926f826eaef6179c092a936eede6c7363e425975/LICENSE) |
| Qdrant / SearXNG / n8n | [Qdrant](https://github.com/qdrant/qdrant/blob/master/LICENSE), [SearXNG](https://github.com/searxng/searxng/blob/master/LICENSE), [n8n](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) |
| ComfyUI and custom nodes | [ComfyUI](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE) and the licenses in each repository referenced in `configs/comfyui-versions.lock.json` |
| SDXL / Wan | [SDXL Open RAIL++-M](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/blob/main/LICENSE.md), [Wan repackaged models](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged) |
| Codex / Aider / Continue / Playwright | [Codex](https://github.com/openai/codex/blob/main/LICENSE), [Aider](https://github.com/Aider-AI/aider/blob/main/LICENSE.txt), [Continue](https://github.com/continuedev/continue/blob/main/LICENSE), [Playwright](https://github.com/microsoft/playwright-python/blob/main/LICENSE) |
| LiteLLM / MCP | [LiteLLM](https://github.com/BerriAI/litellm/blob/main/LICENSE), [MCPO](https://github.com/open-webui/mcpo/blob/main/LICENSE), [MCP servers](https://github.com/modelcontextprotocol/servers/blob/main/LICENSE) |
| Voice and documents | [Whisper](https://github.com/openai/whisper/blob/main/LICENSE), [Silero models](https://github.com/snakers4/silero-models/blob/master/LICENSE), [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE), [Docling](https://github.com/docling-project/docling/blob/main/LICENSE) |

| Runtime dependency | Upstream terms |
| --- | --- |
| Node.js and bundled npm | [Node.js](https://github.com/nodejs/node/blob/v24.15.0/LICENSE), [npm CLI](https://github.com/npm/cli/blob/latest/LICENSE) |
| uv | [MIT](https://github.com/astral-sh/uv/blob/main/LICENSE-MIT) or [Apache 2.0](https://github.com/astral-sh/uv/blob/main/LICENSE-APACHE) |
| NVIDIA Container Toolkit and Windows driver | [Container Toolkit](https://github.com/NVIDIA/nvidia-container-toolkit/blob/main/LICENSE), [NVIDIA software license agreements](https://www.nvidia.com/en-us/drivers/nvidia-license/) |
| Visual Studio Code | [Microsoft product license](https://code.visualstudio.com/license) and [Marketplace terms](https://aka.ms/vsmarketplace-ToU) |
| FastAPI, Uvicorn and multipart parser | [FastAPI](https://github.com/fastapi/fastapi/blob/master/LICENSE), [Uvicorn](https://github.com/Kludex/uvicorn/blob/master/LICENSE.md), [python-multipart](https://github.com/Kludex/python-multipart/blob/master/LICENSE.txt) |
| spaCy English pipeline 3.8.0 | [Official model release](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0), [spaCy license](https://github.com/explosion/spaCy/blob/master/LICENSE) |
| FFmpeg and eSpeak NG | [FFmpeg legal](https://ffmpeg.org/legal.html), [eSpeak NG](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING) |

AI Teacher is optional. Its authorized checkout supplies its own MIT license and upstream notices. This ZIP excludes the checkout, NVIDIA binaries, container images, model weights and dependency environments.
