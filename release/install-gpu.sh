#!/usr/bin/env bash
set -euo pipefail
[[ "$(id -u)" == 0 && "${WSL_DISTRO_NAME:-}" == LocalAI-Center-Alpha && -f /etc/local-ai-center/owned ]]
unset DOCKER_CONTEXT DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH
mode="${1:?GPU mode required}"
case "$mode" in
    cpu) exit 0 ;;
    auto|gpu) ;;
    *) exit 2 ;;
esac

install_runtime() (
    set -e
    flock 9
    cd "$(dirname "$0")"
    python3 -c 'import gpu; raise SystemExit(not gpu.nvidia_devices())'
    if ! command -v nvidia-ctk >/dev/null; then
        apt-get install -y --no-upgrade gnupg
        local_dir="$(mktemp -d)"
        trap 'rm -rf "$local_dir"' EXIT
        curl -fsSL --retry 2 https://nvidia.github.io/libnvidia-container/gpgkey -o "$local_dir/key"
        gpg --batch --dearmor -o "$local_dir/keyring.gpg" "$local_dir/key"
        install -m644 "$local_dir/keyring.gpg" /usr/share/keyrings/local-ai-nvidia.gpg
        printf '%s\n' 'deb [signed-by=/usr/share/keyrings/local-ai-nvidia.gpg] https://nvidia.github.io/libnvidia-container/stable/deb/amd64 /'             >/etc/apt/sources.list.d/local-ai-nvidia.list
        apt-get update
        apt-get install -y --no-upgrade nvidia-container-toolkit
    fi
    if ! docker --host unix:///var/run/docker.sock info --format '{{json .Runtimes}}' | grep -q '"nvidia"'; then
        nvidia-ctk runtime configure --runtime=docker
        systemctl restart docker
    fi
    docker --host unix:///var/run/docker.sock info --format '{{json .Runtimes}}' | grep -q '"nvidia"'
) 9>/run/local-ai-nvidia.lock

# Keep errexit active inside the provisioning subshell.
set +e
install_runtime
result=$?
set -e
if (( result != 0 )); then
    echo 'NVIDIA CUDA provisioning unavailable. Auto will use CPU.' >&2
    [[ "$mode" == auto ]]
fi
