#!/usr/bin/env bash
set -eo pipefail
case "${1:-}" in
    lite|standard|automation|full|check) ;; # Legacy optional stack profiles
    *)
        root="$(dirname "${BASH_SOURCE[0]}")"
        if [[ -z "${WSL_DISTRO_NAME:-}${WSL_INTEROP:-}" ]]; then
            exec bash "$root/launcher/web/install.sh" "$@"
        fi
        exec bash "$root/agents/install.sh" "$@" ;;
esac
source "$(dirname "${BASH_SOURCE[0]}")/installer/environment.sh"
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "===================================="
echo " Local AI Center - Installer"
echo "===================================="

PROFILE="${1:-}"

if [[ -z "$PROFILE" ]]; then
    echo "1. Lite"
    echo "2. Standard"
    echo "3. Automation"
    echo "4. Full"
    echo "5. System check only"
    read -rp "Select profile [1-5]: " choice

    case "$choice" in
        1) PROFILE=lite ;;
        2) PROFILE=standard ;;
        3) PROFILE=automation ;;
        4) PROFILE=full ;;
        5) PROFILE=check ;;
        *) echo "Invalid selection"; exit 1 ;;
    esac
fi

if [[ "$PROFILE" == "check" ]]; then
    exec bash installer/preflight.sh
fi

case "$PROFILE" in
    lite)
        PROFILES=(--profile core)
        SERVICES=(open-webui)
        ;;
    standard)
        PROFILES=(--profile core --profile search --profile knowledge)
        SERVICES=(open-webui searxng qdrant)
        ;;
    automation)
        PROFILES=(--profile core --profile automation)
        SERVICES=(open-webui n8n)
        ;;
    full)
        PROFILES=(--profile '*')
        SERVICES=(open-webui searxng qdrant n8n)
        ;;
    *)
        echo "Unknown profile: $PROFILE"
        exit 1
        ;;
esac

echo "Selected profile: $PROFILE"
export ENABLE_WEB_SEARCH=false
export VECTOR_DB=chroma

if [[ "$PROFILE" == "standard" || "$PROFILE" == "full" ]]; then
    export ENABLE_WEB_SEARCH=true
    export VECTOR_DB=qdrant
fi


for cmd in docker python3 curl ss; do
    command -v "$cmd" >/dev/null || {
        echo "Missing dependency: $cmd"
        exit 1
    }
done

docker info >/dev/null 2>&1 || {
    echo "Docker engine is not available"
    exit 1
}

docker compose version >/dev/null

curl -fsS --max-time 5 \
    http://127.0.0.1:11434/api/tags >/dev/null || {
    echo "Ollama is not running"
    exit 1
}

python3 installer/init-config.py

docker compose "${PROFILES[@]}" config --quiet

python3 installer/check-ports.py "${SERVICES[@]}"

echo "Pre-installation checks passed."

if [[ "${2:-}" == "--dry-run" ]]; then
    echo "Dry run completed. No containers started."
    exit 0
fi

docker compose "${PROFILES[@]}" up -d

printf "%s\n" "$PROFILE" > .install-profile
echo "Installation completed."
docker compose ps
