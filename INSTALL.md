# Installation

1. Check that hardware virtualization is enabled. The installer requires Windows 11 x64, WSL2 and at least 8 GiB of RAM. A fixed NTFS drive hosts the Ubuntu virtual disk. Allow at least 20 GiB for Standard and 45 GiB for Creative. Models and model caches need additional space. For Codex Qwen and the full chat stack, 16 GiB host RAM gives Windows and WSL2 additional headroom.
2. Compare the hash from `Get-FileHash .\Local-AI-Center-v0.1.0-alpha-build.3-Windows-WSL2.zip -Algorithm SHA256` with the supplied SHA256. Extract the ZIP to a local directory and double-click **Install-LocalAI.cmd**.
3. Choose a profile, individual components, the Windows program folder, the WSL virtual disk's Windows folder and the shortcut folder. Leave the Linux data path under `/home/lac`. Keep the extracted directory until setup finishes.
4. If Windows requests a restart, sign back in to the same account. Setup is registered to resume at sign-in. Opening the installer again also restores the pending selection. The isolated distro is named `LocalAI-Center-Alpha`.
5. Open **Local AI Center Alpha** in your selected shortcut folder. Use **Start AI** for the chat stack or **Start All** for installed services. Create the first WebUI account locally before sharing access to the computer.

Codex GPT opens an interactive terminal and prompts for official sign-in on its first launch. Codex Qwen pulls its model through Ollama if required. Choose a project in **Settings**. The **AI Teacher** button opens the installed AZ Agent Kit with either configured Codex mode. For the private [az-agent-kit repository](https://github.com/a-zcare/az-agent-kit), select an authorized local checkout during setup. The installer copies committed files. Check the selected commit for private files before choosing it. The installation uses the existing `AI-TEACHER` data directory.

## Ollama compute

Choose **Auto**, **GPU** or **CPU** during setup or in Launcher Settings. Auto installs the NVIDIA Container Toolkit in the dedicated Ubuntu distribution when a compatible NVIDIA device is available. If GPU startup or the first inference fails, Auto checks CPU startup. GPU mode requires NVIDIA CUDA and reports an error instead of running on CPU. The Status button shows the requested and effective modes. Set Auto again after repairing a device if you previously fell back to CPU. NVIDIA's Windows driver supplies CUDA to WSL. AMD and Intel adapters use CPU inference in this build.

## Apps and models

- **Model Manager** lists the installed Ollama models, downloads or verifies SDXL and experimental Wan 2.1, and imports verified models from Ollama or ComfyUI model stores. Qwen and BGE-M3 use Ollama's registry. Check each model's license before using it.
- **Image Studio** opens ComfyUI. **Video Studio** submits a prompt to the bundled Wan workflow and opens ComfyUI to show the queue. Download the Wan model pack before submitting a prompt. For scripted generation, pass the allocated ComfyUI origin to `scripts/generate-video.py --url`.
- **Voice Studio** provides local speech synthesis and audio transcription forms. Whisper downloads its base model on first use. Silero and Kokoro download model assets on first use and synthesize on CPU. Select `ru` for Silero Aidar (CC BY-NC 4.0) or `en` for Kokoro. Rerun the installer with your existing directories after a pointer-only update to provision the CPU-only TTS wheel and regenerate the Ollama settings (8,192-token context and one resident model).
- **Continue / VS Code** uses VS Code for Windows. Setup can install the editor through winget and provisions Continue in separate editor and extension directories and points its configuration at the allocated Ollama port.
- **Playwright**, **PaddleOCR** and **Docling** are provisioned in dedicated WSL virtual environments. Manage them from an interactive shell as the product user. See the scripts in `integrations/documents`.

## Maintenance

**Backup / Restore** stops the stack and copies its Compose state, configuration, workspace and included service stores. Keep the archive and its SHA256 sidecar together. It is sensitive and may contain database credentials, user files and encryption keys. Restore on the same installation with the same selected components. The prior data is retained under a `before-restore-*` directory. Ollama and ComfyUI models remain on disk and should be backed up separately. Codex sign-in state and tool environments are outside this snapshot.

To move from build 1 or 2 to this build or repair an installation, run a verified copy of the installer from a newly extracted archive. Keep the configured directories. The launcher can also update its program files through **Update**. Set a trusted HTTPS `release-feed.json` URL in Settings, or select a ZIP with its SHA256 sidecar. The feed and ZIP must be served from the same HTTPS directory. A newer release sequence and matching runtime schema are required. Activation preserves the previous program and switches a single settings pointer after validation. **Roll back** switches the program pointer back. Services, models and datasets keep their current state, so use a snapshot when you also need to restore data. Schema migrations require a separate installer procedure.

Use **Settings → Remove runtime** to remove the stack containers and its shortcut while retaining product data. For command-line removal, run from Windows PowerShell after reading the installed product settings in `%LOCALAPPDATA%\LocalAICenter-Alpha\settings.json`:

```powershell
wsl.exe -d LocalAI-Center-Alpha -u lac --exec bash "<LinuxRoot>/release/control.sh" --data "<Data>" uninstall
```

You can then remove the alpha shortcut manually. Retain the virtual disk and data folder for a reinstall. Unregistering a WSL distro erases its virtual disk.

## Capacity for image and video generation

The SDXL Base catalogue entry requires at least 16 GiB RAM and 6 GiB VRAM. The experimental Wan 2.1 pack requires at least 24 GiB RAM and 8 GiB VRAM. Allow additional storage for imported images and generated video. These are profile thresholds. See the release readiness report for actual acceptance results.
