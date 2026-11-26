#!/usr/bin/env bash
# Use when starting Windows QA from Linux is unavoidable. Prefer a native Windows shell.
set -euo pipefail
log="$(mktemp)"
trap 'rm -f "$log"' EXIT
for attempt in 1 2 3; do
    if "$@" >"$log" 2>&1; then
        cat "$log"
        exit 0
    else
        code=$?
    fi
    cat "$log" >&2
    if ! grep -qiE 'UtilAcceptVsock.*accept4 failed 110|HCS_E_CONNECTION_TIMEOUT' "$log"; then
        exit "$code"
    fi
    if (( attempt < 3 )); then sleep "$((2 * attempt))"; fi
done
echo 'Linux-to-Windows interop did not recover. Run the checks in native Windows PowerShell.' >&2
exit "$code"
