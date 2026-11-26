#!/usr/bin/env bash
set -euo pipefail

BASE="${LOCAL_AI_HOME:-$HOME/.local/share/local-ai-center}"

ACTION="${1:-status}"
SERVICE="${2:-all}"

declare -A PORTS=(
    [comfyui]=8191
    [litellm]=4001
    [mcp]=8011
)

declare -A HEALTH=(
    [comfyui]="/system_stats"
    [litellm]="/health/readiness"
    [mcp]="/docs"
)

case "$SERVICE" in
    comfyui|litellm|mcp) SERVICES=("$SERVICE") ;;
    all) SERVICES=(comfyui litellm mcp) ;;
    *) echo "Unknown service: $SERVICE"; exit 1 ;;
esac

case "$ACTION" in
    start|stop|status|logs) ;;
    *) echo "Unknown action: $ACTION"; exit 1 ;;
esac

for name in "${SERVICES[@]}"; do
    unit="local-ai-center-$name.service"
    port="${PORTS[$name]}"
    url="http://127.0.0.1:$port${HEALTH[$name]}"

    case "$ACTION" in
        start)
            if [[ "$name" == "comfyui" &&
                  ! -x "$BASE/ComfyUI/.venv/bin/python" ]]; then
                echo "ComfyUI: NOT INSTALLED"
                continue
            fi

            if ! systemctl --user is-active --quiet "$unit"; then
                if [[ -n "$(ss -H -ltn "sport = :$port")" ]]; then
                    echo "$name: PORT $port BUSY"
                    exit 1
                fi

                systemctl --user start "$unit"
            fi

            echo "Waiting for $name..."

            ready=false

            for ((i=0; i<60; i++)); do
                if curl -fsS --max-time 2 "$url" >/dev/null 2>&1 &&
                   systemctl --user is-active --quiet "$unit"; then
                    ready=true
                    break
                fi
                sleep 2
            done

            if [[ "$ready" == true ]]; then
                echo "$name: READY - port $port"
            else
                echo "$name: NOT READY"
                journalctl --user -u "$unit" -n 15 --no-pager
                exit 1
            fi
            ;;

        stop)
            systemctl --user stop "$unit"
            echo "$name: STOPPED"
            ;;

        status)
            state="$(systemctl --user is-active "$unit" || true)"
            health="OFFLINE"

            if [[ "$state" == "active" ]] &&
               curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
                health="READY"
            fi

            printf "%-12s %-8s %-12s %s\n" \
                "$name" "$port" "$state" "$health"
            ;;

        logs)
            journalctl --user -u "$unit" -n 40 --no-pager
            ;;
    esac
done
