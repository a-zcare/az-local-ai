#!/usr/bin/env bash
set -euo pipefail
[[ "$(id -u)" == 0 && "${WSL_DISTRO_NAME:-}" == LocalAI-Center-Alpha ]] || {
    echo 'Expected the dedicated LocalAI-Center-Alpha distribution' >&2
    exit 1
}
source /etc/os-release
[[ "$ID/$VERSION_ID" == ubuntu/24.04 ]]
mkdir -p /etc/local-ai-center
printf '[boot]\nsystemd=true\n[interop]\nappendWindowsPath=false\n' >/etc/wsl.conf
touch /etc/local-ai-center/owned
