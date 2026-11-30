# AZ AI Center (new) — web launcher

Preview of the single launcher for Windows and Linux. It is installed **next to** the classic
AZ AI Center window, which keeps working unchanged until the owner decides to switch.
This folder is step 18a1 (core); steps 18a2–18a4 add feature parity, Chat/Images and
Settings/Stop all.

## Architecture

| Part | What it does |
| --- | --- |
| `server.py` | Python standard library HTTP server. Listens on `127.0.0.1` only (not configurable), default port 8770 (next free up to 8789). |
| `static/` | Plain HTML, CSS and JavaScript. No CDN, no Node build, no external requests. Strings in `static/i18n/en.json` and `ru.json`. |
| `app.py` | Window (pywebview: WebView2 on Windows, WebKitGTK on Linux) and tray icon (pystray). Closing the window hides it to the tray; **Quit** in the tray closes it. Without pywebview it opens an Edge app window (Windows) or the browser. |
| `install.sh` | Installs the runtime and the shortcut/`.desktop` entry, or removes them (`--uninstall`). |
| `install-windows.ps1` | Windows part, called by `install.sh` from WSL. |

All data and actions go through `az-agents` (`status --json`, `runner pause|resume`), so the
server keeps no runner logic of its own. The runtime carries its own copy of `agents/`; the
classic `~/.local/bin/az-agents` is not replaced.

**Windows.** The server runs in WSL. `app.py` runs with Windows Python from
`%LOCALAPPDATA%\AZ AI Center New\venv`, starts the server through
`wsl.exe -d <distro> -u <user> --exec python3 …/server.py ensure` and opens
`http://127.0.0.1:<port>` (WSL forwards localhost to Windows). This uses the WebView2 that ships
with Windows 11 and needs no compiled helper.

**Linux.** Everything runs locally. Full Linux support and checks are task 28.

## Security

- Random token in `~/.config/az-agents/ui-token` (mode 600), created on first start.
- Every request except `GET /api/health` needs the token: `Authorization: Bearer …` or the
  `az_ui` cookie (`HttpOnly`, `SameSite=Strict`) set after opening `/?token=…` once; the token
  is then removed from the address bar.
- `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (DNS rebinding). Changes need the
  `X-AZ-UI: 1` header and a same-origin `Origin`, bodies are limited to 64 KB.
- Strict Content-Security-Policy, `X-Frame-Options: DENY`, `no-store`; settings in
  `~/.config/az-agents/ui.json` (mode 600) are validated against a fixed list.

## Install, open, remove

From WSL (Windows 11) or Linux, in this repository:

```bash
launcher/web/install.sh                 # install or update
launcher/web/install.sh --uninstall     # remove; the classic window and settings stay
```

- Windows: shortcut **AZ AI Center (new)** on the desktop and in Start. Files in
  `%LOCALAPPDATA%\AZ AI Center New\`. Needs Windows Python 3.10+ (python.org).
- Linux: **AZ AI Center (new)** in the applications menu
  (`~/.local/share/applications/az-ai-center-new.desktop`).
- Browser: `~/.local/share/az-ai-center/web/current/agents/az-agents.sh ui url` prints a
  sign-in link for the running server (`ui ensure` starts it, `ui stop` stops it).

Rollback: `install.sh --uninstall` removes only the new launcher. Updates keep the previous
runtime in `~/.local/share/az-ai-center/web/runtime.*`; to go back, point the `current` link at
it. The classic `%LOCALAPPDATA%\AZ AI Center`, `AZ AI Center.exe`, `launcher.ps1`, the
**AZ AI Center** shortcut and `~/.local/bin/az-agents` are never changed by these scripts.

## Tests

```bash
python3 -m unittest tests.test_web_launcher          # API, token, 127.0.0.1, install/uninstall
python3 tests/web_smoke.py --out /tmp/az-web-smoke   # Playwright + Chromium (separate venv)
```
