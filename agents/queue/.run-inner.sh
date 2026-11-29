#!/usr/bin/env bash
export PATH="$HOME/.local/bin:$PATH"
[ ! -s "$HOME/.nvm/nvm.sh" ] || . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1
exec "${RUNNER_HOME:-$HOME/az-runner}/az-agent-runner.sh" "$@"
