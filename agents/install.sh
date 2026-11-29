#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
win="$here/../launcher/windows"
mkdir -p "$HOME/.local/bin"
install -m 755 "$here/az-agents.sh" "$HOME/.local/bin/az-agents"
printf '%s\n' "$(realpath "$here/..")" > "$HOME/.local/bin/az-center-root"
queue="${RUNNER_HOME:-$HOME/az-runner}"
mkdir -p "$queue"/{pending,done,failed,logs,state}
for script in az-agent-runner.sh .run-inner.sh start.sh az-seed-tasks.sh; do
  target="$queue/$script"
  if [[ -f "$target" ]] && ! cmp -s "$here/queue/$script" "$target"; then
    cp -p "$target" "$target.backup-$(date +%Y%m%d-%H%M%S)"
  fi
  install -m 755 "$here/queue/$script" "$target"
done
if ! command -v powershell.exe >/dev/null; then
  echo "WSL CLI installed. Windows PowerShell is unavailable."
  exit 0
fi
local_win="$(powershell.exe -NoProfile -Command '[Console]::WriteLine($env:LOCALAPPDATA)' | tr -d '\r')"
app="$(wslpath "$local_win")/AZ AI Center"
mkdir -p "$app"
install -m 644 "$win/local-ai-center.ps1" "$app/launcher.ps1"
install -m 644 "$win/az-agents.ico" "$app/local-ai-center.ico"
install -m 644 "$win/Center.cs" "$win/install-local-ai-center.ps1" "$app/"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$app/install-local-ai-center.ps1")" -AppRoot "$(wslpath -w "$app")"
