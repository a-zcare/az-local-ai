#!/usr/bin/env bash
set -eo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/environment.sh"
set -u

MODE="${1:---check}"

if [[ "$MODE" != "--check" && "$MODE" != "--install" ]]; then
    echo "Usage: $0 {--check|--install}"
    exit 1
fi

echo "===== DEPENDENCIES ====="

missing=()

for cmd in git curl python3 unzip jq ffmpeg; do
    if command -v "$cmd" >/dev/null; then
        echo "$cmd: READY"
    else
        echo "$cmd: MISSING"
        missing+=("$cmd")
    fi
done

if [[ "$MODE" == "--install" && ${#missing[@]} -gt 0 ]]; then
    command -v apt-get >/dev/null || {
        echo "Automatic package installation requires Ubuntu/Debian."
        exit 1
    }

    sudo apt-get update
    sudo apt-get install -y "${missing[@]}"
fi

echo "===== AI INFRASTRUCTURE ====="

for cmd in docker ollama uv node npm; do
    if command -v "$cmd" >/dev/null; then
        echo "$cmd: READY"
    else
        echo "$cmd: MISSING"
    fi
done

echo "===== DOCKER ENGINE ====="

if docker info >/dev/null 2>&1; then
    echo "Docker: READY"
else
    echo "Docker: NOT READY"
fi

echo "===== OLLAMA ====="

if curl -fsS --max-time 5 \
    http://127.0.0.1:11434/api/tags >/dev/null; then
    echo "Ollama API: READY"
else
    echo "Ollama API: NOT READY"
fi

echo "Dependency check completed."
