#!/usr/bin/env bash
# Установка AZ Agents: команда az-agents в WSL и окно с ярлыками в Windows.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/bin"
install -m 755 "$here/az-agents.sh" "$HOME/.local/bin/az-agents"
echo "WSL: $HOME/.local/bin/az-agents"

if command -v powershell.exe >/dev/null 2>&1; then
  # PowerShell не запускает скрипты из \\wsl$ надёжно: копируем во временную папку Windows
  win_tmp="$(wslpath "$(powershell.exe -NoProfile -Command '[IO.Path]::GetTempPath()' | tr -d '\r')")/az-agents-install"
  mkdir -p "$win_tmp"
  cp "$here/../launcher/windows/agents.ps1" "$here/../launcher/windows/install-agents.ps1" "$win_tmp/"
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$win_tmp/install-agents.ps1")" | tr -d '\r'
else
  echo "powershell.exe недоступен: окно Windows не установлено (только команда az-agents)."
fi
