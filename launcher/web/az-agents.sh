#!/usr/bin/env bash
# Stable CLI entry point for the active Linux web runtime.
set -euo pipefail
entry="$(readlink -f -- "${BASH_SOURCE[0]}")"
export AZ_CENTER_ROOT="$(dirname -- "$entry")/current"
exec bash "$AZ_CENTER_ROOT/agents/az-agents.sh" "$@"
