# Local AI Center v0.1.0-alpha build 3

Local release candidate based on `a0ea4ea` (build 2). The installer manifest and feed record the exact build 3 commit and archive digest. Build 2 evidence is retained in `git show a0ea4ea:RELEASE_READINESS.md`.

## Build 3 acceptance

| Area | Evidence | Status |
| --- | --- | --- |
| Container CPU fallback | The pinned Ollama container selected CPU in Auto because Docker had no NVIDIA runtime. Qwen3 1.7B generated eight tokens. Docker had no GPU device requests and Ollama reported its CPU backend. | Real pass |
| Container NVIDIA | WSL detected an RTX 4060 Laptop with 8,188 MiB VRAM. The pinned image failed Docker device selection with `could not select device driver ... with capabilities: [[gpu]]`. A diagnostic container with the WSL CUDA device and libraries mounted directly also failed NVML initialization. The shared daemon was left as configured. | Blocked on NVIDIA Container Toolkit in a dedicated distro |
| Codex Qwen | Codex CLI 0.172.0 used Qwen3 1.7B through the container's Responses API. In the workspace-write sandbox it invoked a prepared shell fixture that created two Python files and ran a unit test with exit 0. Independent verification also passed. A less directed prompt created both files and invoked the terminal, but generated invalid Python. The run was stopped after repeated failing tests. | Real tool-chain pass with a prepared command. Autonomous coding remains unreliable on 1.7B |
| Open WebUI RAG | An authenticated request uploaded and indexed a text fixture through Open WebUI, BGE-M3 and Qdrant. The stored point matched the uploaded file ID. The chat API returned the random confirmation code and cited the fixture. | Real API pass |
| Backup and restore | Stopped the test stack, backed up its actual Open WebUI SQLite database and workspace, changed both, then restored. The original account and file returned, SQLite integrity was OK, previous state was retained and an Ollama blob stayed in place. | Real data pass |
| Update and rollback | Windows extracted and verified the candidate ZIP, checked eligibility and rejection cases, then switched and restored the program pointer with scratch settings. | Real archive and pointer check. Full installed update and HTTPS feed pending |
| Kokoro and Silero | Separate real requests to Voice API returned 175,048-byte English and 252,876-byte Russian WAVs with RIFF/WAVE headers. Both ran on CPU with cold model caches. | Real pass |
| SDXL, img2img, Wan 2.1 | WSL exposed 9.7 GiB total RAM, below the catalogue's SDXL 16 GiB and Wan 24 GiB requirements. Both image paths use SDXL Base. Internal graph references and upstream size and SHA256 metadata matched for all four pinned weights. No weights were loaded. Wan stays experimental. | Deferred for capacity |
| Source and Voice API | 13 Python tests, 77 Bash/Python/JSON source checks, Compose validation, actionlint and lightweight Voice API checks passed locally. Hosted GitHub Actions are pending. | Local pass |
| Clean Windows guest | Installation, reboot/resume, shortcut launch, update and restore procedure is below. | Pending |

Windows PowerShell also verified the extracted ZIP and initialized both WinForms entry points. The existing 24-button dispatcher exercise used stubs for external operations. Gitleaks and the package scanner checked the build 3 changes and package inputs. Runtime tests used one model at a time. The scratch Ollama container had a 3 GiB RAM cap with zero container swap, and TTS used a separate 2 GiB CPU service.

The previous build passed native NVIDIA inference with Qwen3 0.6B, a lightweight ComfyUI graph, Whisper audio transcription, authenticated MCP and AI Teacher skills discovery. Those runs did not exercise the build 3 container NVIDIA path or the full visual models. The Windows transport fault-injection tests simulate errors. Archive extraction and pointer-switch tests exercise real files with scratch settings.

## Clean Windows 11 VM acceptance

Use a fresh Windows 11 x64 VM with nested virtualization enabled and a fixed NTFS drive. Run PowerShell as administrator for the installation phase. Keep the extracted directory through restart. Use a dedicated CUDA-capable WSL host or GPU-enabled VM for the NVIDIA run. Save installer output, effective compute mode, service logs and model outputs as evidence. Keep sensitive logs and user fixtures outside the release ZIP.

1. Verify the release ZIP SHA256 against the supplied sidecar. Extract to `C:\QA\LocalAI` and start with the dry-run phase.
2. Use CPU for the first clean install. If the worker returns exit 10, reboot and run Resume with the same package. Use Acceptance to rerun endpoint and inference checks after installation. Manually open the actual installed shortcut and review the launcher logs.
3. Run Maintenance to verify snapshot and restore with a real workspace file. For upgrade and rollback, install build 2 in a separate clean VM with the same scenario, then run Maintenance with the build 3 ZIP and sidecar. For hosted update acceptance, place the ZIP and generated feed in the same trusted HTTPS directory and exercise Check, Download and Roll back through the launcher.
4. Repeat the installation on a fresh GPU-capable guest using `-Compute GPU`. Confirm nonzero model VRAM in `/api/ps`. On a separate CPU-only guest choose Auto and verify requested Auto, effective CPU and zero model VRAM.
5. Add the Creative components through setup on the GPU guest for graphics and voice checks. Run one heavy workload at a time. For document QA, attach a fixture containing a random value and confirm both the value and the cited source. For Codex Qwen, ask it to create two Python files and execute a unit test. For SDXL, generate a PNG and reuse it as the source for image-to-image. For Wan video, check that the output decodes and record its dimensions, duration, peak usage and any stability issues. Stop any run that exceeds available RAM or VRAM or causes sustained swap growth. Allow at least 16 GiB RAM and 6 GiB VRAM for SDXL or 24 GiB RAM and 8 GiB VRAM for Wan.

```powershell
$root = 'C:\QA\LocalAI'
$qa = Join-Path $root 'tests\windows-vm-release.ps1'
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $qa -Package $root -Phase Verify
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $qa -Package $root -Phase Install -Compute CPU -DisposableVm
# Run after reboot only when the installer returned exit 10.
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $qa -Package $root -Phase Resume -Compute CPU -DisposableVm
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $qa -Package $root -Phase Maintenance -DisposableVm
# In the separate upgrade VM where the scenario installed build 2:
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File $qa -Package C:\QA\Build2 -Phase Maintenance -DisposableVm -UpgradeArchive 'C:\QA\Local-AI-Center-v0.1.0-alpha-build.3-Windows-WSL2.zip'
```

The source checkout includes `tests/functional-release.py` with `codex-tools`, `webui-rag`, `voice` and image CLI probes. Pass only explicit loopback origins for a disposable stack. `webui-rag` creates an account and stores a fixture. The GPU provisioning path is intended for an isolated product distro. [NVIDIA Container Toolkit installation guide](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html)
