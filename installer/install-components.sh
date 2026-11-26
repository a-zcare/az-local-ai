#!/usr/bin/env bash
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/installer/environment.sh"

BASE="${LOCAL_AI_HOME:-$HOME/.local/share/local-ai-center}"
export LOCAL_AI_HOME="$BASE"

PROFILE="${1:-help}"

install_env() {
    local name="$1"
    local requirements="$2"

    echo "Installing $name..."

    if [[ ! -x "$BASE/$name/bin/python" ]]; then
        uv venv --python 3.12 "$BASE/$name"
    fi

    uv pip install \
        --python "$BASE/$name/bin/python" \
        -r "$requirements"

    uv pip check --python "$BASE/$name/bin/python"
}

install_documents() {
    install_env docling-env \
        "$ROOT/integrations/documents/requirements-docling.lock.txt"

    install_env paddle-env \
        "$ROOT/integrations/documents/requirements-ocr.lock.txt"

    install_env tools-env \
        "$ROOT/integrations/documents/requirements-mcp.lock.txt"

    mkdir -p "$BASE/tools"

    cp "$ROOT"/integrations/documents/*.py "$BASE/tools/"

    echo "Documents installed."
}

install_voice() {
    install_env tts-env \
        "$ROOT/integrations/voice/requirements-tts.lock.txt"

    uv tool install --python 3.12 \
        "openai-whisper==20250625"

    echo "Voice installed."
}

install_developer() {
    uv tool install --python 3.12 \
        "aider-chat==0.86.2"

    if command -v code >/dev/null; then
        code --install-extension Continue.continue
    fi

    echo "Developer tools installed."
}

install_gateway() {
    uv tool install --python 3.12 \
        "litellm[proxy]==1.111.0"

    uv tool install --python 3.12 \
        "mcpo==0.0.21"

    echo "Gateway tools installed."
}

if [[ "$PROFILE" == "help" ]]; then
    echo "Available components:"
    echo "  documents"
    echo "  voice"
    echo "  developer"
    echo "  gateway"
    echo "  all"
    exit 0
fi

command -v uv >/dev/null || {
    echo "Missing uv. Run installer/install-runtime.sh first."
    exit 1
}

if [[ "${2:-}" == "--dry-run" ]]; then
    case "$PROFILE" in
        documents|voice|developer|gateway|all) ;;
        *) echo "Unknown profile"; exit 1 ;;
    esac

    echo "Profile: $PROFILE"
    echo "Installation directory: $BASE"
    echo "DRY RUN: no packages installed"
    exit 0
fi

mkdir -p "$BASE"/{workspace,logs,tools}

case "$PROFILE" in
    documents) install_documents ;;
    voice) install_voice ;;
    developer) install_developer ;;
    gateway) install_gateway ;;
    all)
        install_documents
        install_voice
        install_developer
        install_gateway
        ;;
    *) echo "Unknown component: $PROFILE"; exit 1 ;;
esac

echo "Installation completed: $PROFILE"
