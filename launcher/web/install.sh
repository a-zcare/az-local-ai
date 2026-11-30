#!/usr/bin/env bash
# Install "AZ AI Center (new)" NEXT TO the classic AZ AI Center.
#   launcher/web/install.sh [--uninstall] [--no-windows] [--browser-only]
# WSL/Linux runtime: ${XDG_DATA_HOME:-~/.local/share}/az-ai-center/web/runtime.* (+ "current" link).
# WSL: also %LOCALAPPDATA%\AZ AI Center New\ with the "AZ AI Center (new)" shortcuts.
# Linux: ~/.local/share/applications/az-ai-center-new.desktop.
# Never replaces the classic CLI, az-center-root or the classic runtime.* folders,
# %LOCALAPPDATA%\AZ AI Center or the "AZ AI Center" shortcut. Settings in ~/.config/az-agents are shared.
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd -- "$here/../.." && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}/az-ai-center/web"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
cli="$HOME/.local/bin/az-agents"
cli_target="$data/az-agents.sh"
mode=install; windows=auto; browser_only=0
for arg in "$@"; do
    case "$arg" in
        --uninstall) mode=uninstall ;;
        --no-windows) windows=no ;;
        --browser-only) browser_only=1 ;;
        *) echo 'Usage: launcher/web/install.sh [--uninstall] [--no-windows] [--browser-only]'; exit 2 ;;
    esac
done
if (( EUID == 0 )); then echo 'Run this installer as your regular user.'; exit 1; fi
is_wsl=0
native=1
if [[ -n "${WSL_DISTRO_NAME:-}${WSL_INTEROP:-}" ]]; then
    native=0
    if [[ "$windows" == auto ]]; then
        command -v powershell.exe >/dev/null && command -v wslpath >/dev/null || {
            echo 'Windows interop is required. Use --no-windows to install only the WSL runtime.' >&2
            exit 1
        }
        is_wsl=1
    fi
fi

if (( native && !browser_only )) && [[ "$mode" == install ]]; then
    desktop_ready() {
        /usr/bin/python3 -m venv --help >/dev/null 2>&1 &&
        /usr/bin/python3 -c 'import ensurepip, gi; gi.require_version("WebKit2", "4.1"); gi.require_version("AyatanaAppIndicator3", "0.1"); from gi.repository import WebKit2, AyatanaAppIndicator3' >/dev/null 2>&1 &&
        command -v xdg-open >/dev/null && command -v script >/dev/null && command -v ss >/dev/null
    }
    if ! desktop_ready; then
        if command -v apt-get >/dev/null; then
            sudo apt-get update
            sudo apt-get install --no-remove python3 python3-venv python3-gi python3-gi-cairo \
                gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-ayatanaappindicator3-0.1 xdg-utils util-linux iproute2
        elif command -v dnf >/dev/null; then
            sudo dnf install python3 python3-pip python3-gobject python3-cairo gtk3 \
                webkit2gtk4.1 libayatana-appindicator-gtk3 xdg-utils /usr/bin/script iproute
        else
            echo 'Install Python venv, GTK 3, WebKitGTK 4.1 and Ayatana AppIndicator, or use --browser-only.' >&2
            exit 1
        fi
    fi
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo 'Python 3.10 or newer is required.'; exit 1; }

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
    if (( native )); then
        python3 "$here/linux_desktop.py" remove
        if [[ "$(readlink -- "$cli")" == "$cli_target" ]]; then
            rm -- "$cli"
        fi
        rm -f -- "$cli_target"
        if [[ -f "$data/desktop-venv/.az-center-desktop-venv" && ! -L "$data/desktop-venv" ]]; then
            rm -r -- "$data/desktop-venv"
        fi
    fi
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
if (( native && !browser_only )); then
    desktop_venv="$data/desktop-venv"
    if [[ ! -x "$desktop_venv/bin/python" ]]; then
        staging="$(mktemp -d "$data/.desktop-venv.XXXXXXXX")"
        trap 'rm -rf -- "$staging"' EXIT
        /usr/bin/python3 -m venv --system-site-packages "$staging"
        "$staging/bin/python" -m pip --disable-pip-version-check install --only-binary=:all: --no-binary=proxy-tools -r "$here/requirements-linux.txt"
        touch "$staging/.az-center-desktop-venv"
        mv -T -- "$staging" "$desktop_venv"
        trap - EXIT
    fi
fi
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
elif (( native )); then
    python3 "$here/linux_desktop.py" install "$browser_only"
    install -m 700 -- "$here/az-agents.sh" "$cli_target"
    if [[ ! -e "$cli" && ! -L "$cli" && ! -e "$HOME/.local/bin/az-center-root" ]]; then
        mkdir -p "$(dirname -- "$cli")"
        ln -s -- "$cli_target" "$cli"
    fi
    echo 'Installed. Open "AZ AI Center" from the applications menu.'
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
fi
