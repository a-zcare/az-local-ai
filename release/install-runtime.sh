#!/usr/bin/env bash
set -euo pipefail
[[ "$(id -u)" == 0 && "${WSL_DISTRO_NAME:-}" == LocalAI-Center-Alpha && -f /etc/local-ai-center/owned ]]
export DEBIAN_FRONTEND=noninteractive
exec 9>/run/local-ai-install-runtime.lock
flock -w 60 9 || { echo 'A previous runtime provisioning process is still active. Resume later.' >&2; exit 1; }
if [[ -n "$(dpkg --audit)" ]]; then
    dpkg --configure -a
fi
packages=(python3 ca-certificates curl git ffmpeg espeak-ng)
if [[ "$1" == docker ]]; then
    packages+=(docker.io docker-compose-v2)
fi
missing=()
for package in "${packages[@]}"; do
    if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -qx 'install ok installed'; then
        missing+=("$package")
    fi
done
if (( ${#missing[@]} )); then
    apt-get update
    apt-get install -y --no-upgrade "${missing[@]}"
fi
id lac >/dev/null 2>&1 || useradd --create-home --shell /bin/bash lac
if [[ "${3:-}" == playwright ]]; then
    browser_deps=(libnss3 libnspr4 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64
        libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2t64
        libglib2.0-0t64 libdbus-1-3 libx11-6 libxcb1 libxext6 libdrm2 fonts-liberation)
    apt-get install -y --no-upgrade "${browser_deps[@]}"
fi
if [[ "$1" == docker ]]; then
    systemctl enable --now docker
    usermod -aG docker lac
fi
loginctl enable-linger lac
# The distribution is dedicated to this product. Never run services as root.
mkdir -p -- "$2"
[[ "$(stat -f -c %T -- "$2")" == ext2/ext3 ]] || {
    echo 'Data must reside on the WSL ext4 filesystem' >&2
    exit 1
}
if [[ "$(stat -c %U -- "$2")" != lac ]]; then
    [[ -z "$(ls -A -- "$2")" ]] || { echo 'Data directory must be empty'; exit 1; }
    chown lac:lac -- "$2"
fi
chmod 700 -- "$2"
