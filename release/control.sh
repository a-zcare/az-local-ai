#!/usr/bin/env bash
set -euo pipefail
uid="$(id -u)"
[[ "$uid" != 0 ]]
export HOME=/home/lac
export XDG_RUNTIME_DIR="/run/user/$uid"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
exec python3 -u "$(dirname "${BASH_SOURCE[0]}")/stack.py" "$@"
