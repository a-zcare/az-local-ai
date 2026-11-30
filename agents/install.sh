#!/usr/bin/env bash
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname -- "$here")"
bin="$HOME/.local/bin"
data="${XDG_DATA_HOME:-$HOME/.local/share}/az-ai-center"
queue="${RUNNER_HOME:-$HOME/az-runner}"
mode="${1:-install}"
case "$mode" in
    install|--check|--uninstall) ;;
    *) echo 'Usage: install.sh [--check|--uninstall]'; exit 2 ;;
esac
if (( EUID == 0 )); then
    echo 'Run this installer as your regular WSL user.'
    exit 1
fi
export PATH="$bin:$PATH"
if [[ "$mode" != --uninstall ]]; then
    missing=()
    for tool in git python3 tmux; do
        command -v "$tool" >/dev/null || missing+=("$tool")
    done
    if (( ${#missing[@]} )); then
        printf 'Missing required tools: %s\nOn Ubuntu/Debian run: sudo apt update && sudo apt install -y git python3 tmux\n' "${missing[*]}"
        exit 1
    fi
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
        echo 'Python 3.10 or newer is required. Update your WSL distribution or Python.'
        exit 1
    fi
fi
if ! command -v wsl.exe wslpath powershell.exe >/dev/null || [[ -z "${WSL_DISTRO_NAME:-}" ]]; then
    echo 'Run this inside WSL2 on Windows 11 with Windows interop enabled. On Windows, start with wsl --install.'
    exit 1
fi
distro="$WSL_DISTRO_NAME"
linux_user="$(id -un)"
listing="$(WSL_UTF8=1 wsl.exe -l -v | tr -d '\000\r')"
if ! awk -v name="$distro" '
    {sub(/^[* ]+/, ""); sub(/ +$/, "")}
    $0 ~ /  +[^ ]+  +2$/ {sub(/  +[^ ]+  +2$/, ""); if ($0 == name) found=1}
    END {exit !found}
' <<<"$listing"; then
    printf 'WSL2 is required. In Windows PowerShell run: wsl --set-version "%s" 2\n' "$distro"
    exit 1
fi
win="$(powershell.exe -NoProfile -Command '[Console]::WriteLine([Environment]::OSVersion.Version.Build); [Console]::WriteLine($env:LOCALAPPDATA)' | tr -d '\r')"
build="${win%%$'\n'*}"
local_win="${win#*$'\n'}"
if [[ ! "$build" =~ ^[0-9]+$ ]] || (( build < 22000 )) || [[ "$local_win" == "$win" || -z "$local_win" ]]; then
    echo 'Windows 11 and Windows PowerShell are required. Run from your Windows desktop session.'
    exit 1
fi
app="$(wslpath -u "$local_win")/AZ AI Center"
win_args=()
if [[ -n "${AZ_CENTER_WINDOWS_DIR:-}" ]]; then
    app="$AZ_CENTER_WINDOWS_DIR"
    win_args+=(-SkipShortcuts)
fi
app_win="$(wslpath -w "$app")"
win_installer="$root/launcher/windows/install-local-ai-center.ps1"
install_windows() {
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$win_installer")" \
        -AppRoot "$app_win" -Distro "$distro" -LinuxUser "$linux_user" "${win_args[@]}" "$@"
}

if [[ "$mode" == --uninstall ]]; then
    if [[ -d "$data" ]]; then
        exec 8>"$data/install.lock"
        flock -w 15 8 || { echo 'Another installation is running.'; exit 1; }
    fi
    if [[ -f "$app/.az-center-installed" ]]; then install_windows -Uninstall; fi
    if [[ -f "$data/installed" ]]; then
        runtime="$(cat "$bin/az-center-root" 2>/dev/null || true)"
        if [[ "${runtime%/*}" == "$data" && "${runtime##*/}" == runtime.* && -f "$runtime/.az-center-runtime" ]]; then
            rm -f -- "$bin/az-center-root" "$bin/az-agents"
        fi
        for runtime in "$data"/runtime.*; do
            if [[ -f "$runtime/.az-center-runtime" && ! -L "$runtime" ]]; then rm -r -- "$runtime"; fi
        done
        rm -f -- "$data/installed"
    fi
    echo 'AZ AI Center removed. Settings, queue, logs and optional stack are kept.'
    exit 0
fi

if [[ -s "$HOME/.nvm/nvm.sh" ]]; then
    set +u
    source "$HOME/.nvm/nvm.sh" >/dev/null 2>&1 || true
    set -u
fi
if ! command -v claude >/dev/null && ! command -v codex >/dev/null; then
    cat <<'HELP'
Install at least one agent in WSL, then sign in:
  Claude Code: curl -fsSL https://claude.ai/install.sh | bash
               claude auth login
  Codex (with Node.js and npm): npm install -g @openai/codex
                               codex login
You can install AZ AI Center now and connect an agent later.
HELP
fi
if ! command -v ollama >/dev/null; then
    echo 'Optional: install Ollama for local models. https://docs.ollama.com/linux'
fi
if [[ "$mode" == --check ]]; then
    echo "Requirements passed: Windows 11, WSL2 ($distro), git, Python and tmux."
    exit 0
fi

umask 077
mkdir -p "$bin" "$data" "$queue"/{pending,done,failed,logs,state}
exec 8>"$data/install.lock"
flock -w 15 8 || { echo 'Another installation is running.'; exit 1; }
runtime="$(mktemp -d "$data/runtime.XXXXXXXX")"
touch "$runtime/.az-center-runtime"
cp -a -- "$root/agents" "$root/launcher" "$runtime/"
install_windows
for script in az-agent-runner.sh .run-inner.sh start.sh az-seed-tasks.sh; do
    target="$queue/$script"
    if [[ -f "$target" ]] && ! cmp -s "$here/queue/$script" "$target"; then
        cp -p -- "$target" "$(mktemp "$target.backup.XXXXXXXX")"
    fi
    install -m 755 "$here/queue/$script" "$target.new"
    mv -fT -- "$target.new" "$target"
done
install -m 755 "$here/az-agents.sh" "$bin/az-agents.new"
printf '%s\n' "$runtime" > "$bin/az-center-root.new"
touch "$data/installed"
mv -fT -- "$bin/az-center-root.new" "$bin/az-center-root"
mv -fT -- "$bin/az-agents.new" "$bin/az-agents"
printf 'Installed for %s. In Windows Explorer, open %s\\AZ AI Center.exe or use the AZ AI Center shortcut.\n' "$distro" "$app_win"
printf 'For the CLI in this shell, run: export PATH="$HOME/.local/bin:$PATH"\n'
