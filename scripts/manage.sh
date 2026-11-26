#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "${1:-help}" in
    start)
        PROFILE="${2:-$(cat .install-profile 2>/dev/null || echo standard)}"
        ./install.sh "$PROFILE"
        ;;
    stop)
        docker compose --profile '*' stop
        ;;
    status)
        docker compose --profile '*' ps -a
        ;;
    logs)
        docker compose --profile '*' logs --tail=50
        ;;
    check)
        bash installer/preflight.sh
        ;;
    hardware)
        python3 installer/hardware.py
        ;;
    dependencies)
        bash installer/dependencies.sh --check
        ;;
    links)
        python3 - <<'PY'
from pathlib import Path

env = dict(
    line.split("=", 1)
    for line in Path(".env").read_text().splitlines()
    if "=" in line and not line.startswith("#")
)

for name, key in [
    ("AI Chat", "WEBUI_PORT"),
    ("Search", "SEARXNG_PORT"),
    ("Qdrant", "QDRANT_PORT"),
    ("Automation", "N8N_PORT")
]:
    suffix = "/dashboard" if name == "Qdrant" else ""
    print(f"{name:15} http://localhost:{env[key]}{suffix}")
PY
        ;;
    *)
        echo "Local AI Center"
        echo "  start [lite|standard|automation|full]"
        echo "  stop"
        echo "  status"
        echo "  logs"
        echo "  check"
        echo "  hardware"
        echo "  dependencies"
        echo "  links"
        ;;
esac
