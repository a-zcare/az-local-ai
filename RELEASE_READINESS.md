# Local AI Center v0.1.0-alpha · build 2

This is a local release candidate based on build 1, commit `383ed05`. The generated ZIP, checksum and release feed identify the exact source commit. The working personal installation is outside the test scope.

## Acceptance evidence

| Area | Observed result |
| --- | --- |
| Windows, WSL and shortcuts | Windows PowerShell parsed the scripts and the extracted setup dry-run verified 105 manifest entries with WSL exit 0. A scratch COM shortcut launched the hidden worker through a path with spaces. Recreating it kept the existing link byte-for-byte. Clean VM, WSL enablement and reboot/resume are pending. |
| NVIDIA | WSL detected an RTX 4060 Laptop GPU with compute capability 8.9. Direct CUDA driver initialization, primary context and stream creation succeeded. The Qwen3 1.7B CUDA model load failed with `CUDA-capable device(s) is/are busy or unavailable`. A second, isolated native Ollama run with Qwen3 0.6B and CUDA v13 generated six tokens, and `/api/ps` reported **1,062,522,060 bytes in VRAM**. |
| Ollama CPU | An isolated Ollama 0.40.16 process generated `Hello.` with Qwen3 1.7B, a 1,024-token context and CPU acceleration settings. |
| Codex Qwen | Codex CLI 0.172.0 returned `Hello!` through Qwen3 0.6B on the isolated native Ollama CUDA backend. The Responses request returned HTTP 200 in 36.33 seconds. The first CPU run using the bundled default Qwen3 1.7B reached the same endpoint and timed out during model loading. |
| AI Teacher | The copied Git tree exposed **38** project skills to Codex app-server through `skills/list`, including `az-release`. |
| MCP | Authenticated filesystem listing returned a fixture file. The same request without a token was rejected. |
| Backup and restore | SQLite was written, backed up, modified and restored to the original value. `PRAGMA integrity_check` returned `ok`, the pre-restore database retained the later value and a model fixture remained unchanged. |
| Launcher | All 24 WinForms button events reached the expected dispatcher target with external processes and dialogs stubbed. |
| WSL recovery | `UtilAcceptVsock:273: accept4 failed 110` was reproduced starting Windows PowerShell from WSL. The bounded Linux QA wrapper recovered on retry, and the Windows wrapper passed injected failure, exhaustion and non-retryable error cases. These cases do not exercise Windows reboot. |
| RAG | Ollama BGE-M3 returned 1,024-dimensional embeddings, and Qdrant returned the correct top result. The final Qwen answer timed out during model loading. Open WebUI RAG still needs a complete acceptance pass. |
| Voice STT | A real WAV upload returned a Whisper Base transcription containing “quick brown fox”. The recognizer substituted “dumps” for “jumps” in the synthetic sample. |
| Voice TTS | The first Kokoro run timed out. The retry exposed its attempt to install the missing spaCy English pipeline at request time. Added the official, SHA256-pinned pipeline to provisioning and mapped backend failures to HTTP 503/504. A retry with the pipeline installed returned HTTP 504 at the 300-second limit. Audio synthesis remains unverified. |
| ComfyUI | The pinned ComfyUI revision accepted an `EmptyImage → SaveImage` job, reported success in history and returned a 388-byte PNG via `/view`. SDXL prompt-to-image generation and Wan remain unverified. |
| Update | Windows verified ZIP extraction and transitional settings, rejected stale sequence, incompatible schema, insecure HTTP feed, wrong SHA256 and a traversal entry. Program activation and rollback restored the old program path with data retained. Running the full updater against a real hosted feed and installed WSL stack is pending. |

The pinned Docker NVIDIA path and an actual GPU response in the product distribution remain release gates. The active host showed high memory pressure and near-full swap, so it is not a clean capacity baseline. The native GPU result validates inference on this WSL host. The production NVIDIA Container Toolkit path and the shipped default Qwen model still require acceptance.

## Running the remaining VM checks

Use a disposable Windows 11 x64 VM with nested virtualization enabled. For NVIDIA acceptance, use a machine or VM where WSL sees a supported NVIDIA adapter. Keep the extracted package directory across reboot.

```powershell
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\tests\windows-vm-release.ps1 -Package C:\QA\LocalAI -Phase Verify
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\tests\windows-vm-release.ps1 -Package C:\QA\LocalAI -Phase Install -DisposableVm
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\tests\windows-vm-release.ps1 -Package C:\QA\LocalAI -Phase Resume -DisposableVm
```

Exit code 10 requests a reboot. The acceptance phase checks the actual shortcut, dependency startup from Open WebUI, Windows loopback APIs, generated tokens and shutdown of the test stack. Run again for GPU on a separate GPU-enabled VM or specify `-Compute GPU` for the initial installation. Pass an extracted ZIP to the Windows test helpers and test rollback against a known newer compatible candidate before publishing.

Windows transport, shortcut and update tests also run through `tests/test-windows-release.ps1 -Archive <ZIP>`. The Python suite covers 12 test cases, including mocked fallback and dependency ordering. Bash, Python and JSON validation covers 78 files. The WinForms dispatcher test invokes each button event with external effects stubbed. Real browser, terminal and dialog interactions still need VM acceptance.

Linux probes live in `tests/functional-release.py`. Use them only against an isolated stack. The probes accept loopback origins for Ollama, Qdrant, MCPO, ComfyUI and Voice Studio. For MCP, set `LAC_MCP_TOKEN` in the environment and use a test workspace containing `lac-mcp-probe.txt`.

## Limitations

- AMD and Intel run on CPU in this bundle. ROCm, Vulkan and Intel GPU paths remain outside acceptance.
- Program rollback keeps current data and runtime configuration. Runtime-schema changes need a separate migration. This candidate includes an example release feed and uses a manually configured trusted HTTPS endpoint.
- Test the full SDXL and Wan workflows with their verified weights and compatible memory. Video remains experimental.
- Keep live model downloads and benchmark outputs outside the installer ZIP. Run Gitleaks and the package scan on the final commit.

[Microsoft WSL interop report](https://github.com/microsoft/WSL/issues/13864) · [NVIDIA Container Toolkit installation](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html) · [NVIDIA CUDA on WSL](https://docs.nvidia.com/cuda/wsl-user-guide/)
