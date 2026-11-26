#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "${1:-help}" in
    list)
        ollama list
        ;;
    images)
        python3 scripts/image-models.py
        ;;
    running)
        ollama ps
        ;;
    recommend)
        python3 installer/hardware.py
        ;;
    catalog)
        python3 -m json.tool models/ollama.json
        ;;
    install)
        bash models/download-ollama.sh "${2:-standard}"
        ;;
    pull)
        ollama pull "${2:?Model name required}"
        ;;
    info)
        ollama show "${2:?Model name required}"
        ;;
    unload)
        ollama stop "${2:?Model name required}"
        ;;
    *)
        echo "Local AI Center - Model Manager"
        echo "  list"
        echo "  running"
        echo "  images"
        echo "  recommend"
        echo "  catalog"
        echo "  install [lite|standard|advanced|knowledge]"
        echo "  pull MODEL"
        echo "  info MODEL"
        echo "  unload MODEL"
        ;;
esac
