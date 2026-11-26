#!/usr/bin/env bash
set -euo pipefail

case "${1:-standard}" in
    lite)
        ollama pull qwen3:4b
        ;;
    standard)
        ollama pull qwen3.5:9b
        ;;
    advanced)
        ollama pull qwen3:14b
        ;;
    knowledge)
        ollama pull bge-m3:latest
        ;;
    *)
        echo "Usage: $0 {lite|standard|advanced|knowledge}"
        exit 1
        ;;
esac
