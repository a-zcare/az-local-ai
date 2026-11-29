#!/usr/bin/env bash
set -euo pipefail
exec python3 "${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf %s "$HOME/dev/az-local-ai")}/agents/runner.py" "$@"
