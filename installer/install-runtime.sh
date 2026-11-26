#!/usr/bin/env bash
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/installer/environment.sh"

if [[ ! -f /etc/os-release ]]; then
    echo "Unsupported operating system"
    exit 1
fi

source /etc/os-release

case "$ID" in
    ubuntu|debian) ;;
    *)
        echo "Automatic installation supports Ubuntu/Debian"
        exit 1
        ;;
esac

if [[ "${1:-}" != "--install" ]]; then
    echo "Installation requires explicit --install"
    bash "$ROOT/installer/dependencies.sh" --check
    exit 0
fi

bash "$ROOT/installer/dependencies.sh" --install

if ! command -v docker >/dev/null; then
    echo "Docker installation required:"
    echo "https://docs.docker.com/engine/install/"
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    echo "Docker engine is not accessible."
    exit 1
fi

docker compose version

if ! command -v node >/dev/null ||
   ! command -v npm >/dev/null; then
    sudo apt-get update
    sudo apt-get install -y nodejs npm
fi

TEMP="$(mktemp -d)"
trap 'rm -rf "$TEMP"' EXIT

if ! command -v uv >/dev/null; then
    curl -fsSL https://astral.sh/uv/install.sh \
        -o "$TEMP/uv-install.sh"

    bash "$TEMP/uv-install.sh"
    export PATH="$HOME/.local/bin:$PATH"
fi

if ! command -v ollama >/dev/null; then
    curl -fsSL https://ollama.com/install.sh \
        -o "$TEMP/ollama-install.sh"

    sh "$TEMP/ollama-install.sh"
fi

echo "===== FINAL CHECK ====="

for cmd in docker ollama uv node npm; do
    command -v "$cmd" || exit 1
done

echo "Runtime installation completed."
