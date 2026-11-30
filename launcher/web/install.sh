#!/usr/bin/env bash
# Install "AZ AI Center (new)" NEXT TO the classic AZ AI Center.
#   launcher/web/install.sh [--uninstall] [--no-windows]
# WSL/Linux runtime: ${XDG_DATA_HOME:-~/.local/share}/az-ai-center/web/runtime.* (+ "current" link).
# WSL: also %LOCALAPPDATA%\AZ AI Center New\ with the "AZ AI Center (new)" shortcuts.
# Linux: ~/.local/share/applications/az-ai-center-new.desktop.
# Never touches ~/.local/bin/az-agents, ~/.local/bin/az-center-root, the classic runtime.* folders,
# %LOCALAPPDATA%\AZ AI Center or the "AZ AI Center" shortcut. Settings in ~/.config/az-agents are shared.
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd -- "$here/../.." && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}/az-ai-center/web"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mode=install; windows=auto
for arg in "$@"; do
    case "$arg" in
        --uninstall) mode=uninstall ;;
        --no-windows) windows=no ;;
        *) echo 'Usage: launcher/web/install.sh [--uninstall] [--no-windows]'; exit 2 ;;
    esac
done
if (( EUID == 0 )); then echo 'Run this installer as your regular user.'; exit 1; fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo 'Python 3.10 or newer is required.'; exit 1; }
is_wsl=0
if [[ "$windows" == auto && -n "${WSL_DISTRO_NAME:-}" ]] && command -v powershell.exe wslpath >/dev/null; then is_wsl=1; fi

win_installer() {
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$here/install-windows.ps1")" "$@"
}

# Keep the lock outside the runtime directory so uninstall can remove that directory
# without racing another process waiting on the lock.
umask 077
mkdir -p "$(dirname -- "$data")"
exec 8>"${data}.lock"
flock -w 15 8 || { echo 'Another installation is running.'; exit 1; }

if [[ "$mode" == uninstall ]]; then
    if [[ -f "$data/current/launcher/web/server.py" ]]; then python3 "$data/current/launcher/web/server.py" stop || true; fi
    (( is_wsl )) && win_installer -Uninstall
    rm -f -- "$apps/az-ai-center-new.desktop"
    for runtime in "$data"/runtime.*; do
        [[ -f "$runtime/.az-center-web-runtime" && ! -L "$runtime" ]] && rm -r -- "$runtime"
    done
    rm -f -- "$data/current" "$data/install.lock"
    rmdir -- "$data" 2>/dev/null || true
    echo 'AZ AI Center (new) removed. The classic AZ AI Center and settings in ~/.config/az-agents were kept.'
    exit 0
fi

mkdir -p "$data"
runtime="$(mktemp -d "$data/runtime.XXXXXXXX")"
mkdir -p "$runtime/launcher"
cp -a -- "$root/LICENSE" "$root/THIRD_PARTY_LICENSES.md" "$root/agents" "$runtime/"
cp -a -- "$root/launcher/web" "$runtime/launcher/"
mkdir -p "$runtime/launcher/windows" "$runtime/workflows/comfyui/api"
cp -- "$root/workflows/comfyui/api/fast.json" "$runtime/workflows/comfyui/api/"
cp -a -- "$root/launcher/windows/az-agents.ico" "$runtime/launcher/windows/"
find "$runtime" -name __pycache__ -prune -exec rm -rf {} +
touch "$runtime/.az-center-web-runtime"
ln -sfnT -- "$runtime" "$data/current.new"
mv -fT -- "$data/current.new" "$data/current"
# Restart a running server so it serves the new files.
python3 "$runtime/launcher/web/server.py" stop >/dev/null 2>&1 || true

if (( is_wsl )); then
    win_installer -Distro "$WSL_DISTRO_NAME" -LinuxUser "$(id -un)" -Runtime "$data/current"
else
    mkdir -p "$apps"
    cat > "$apps/az-ai-center-new.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=AZ AI Center (new)
Comment=Local AI launcher (web, 127.0.0.1)
Exec=python3 "$data/current/launcher/web/app.py"
Icon=$data/current/launcher/web/static/icon.svg
Terminal=false
Categories=Development;Utility;
DESKTOP
    chmod 644 "$apps/az-ai-center-new.desktop"
    echo "Installed. Open \"AZ AI Center (new)\" from the applications menu, or run: python3 \"$data/current/launcher/web/app.py\""
    echo 'Optional window and tray: pip install -r launcher/web/requirements-linux.txt (see that file).'
fi
