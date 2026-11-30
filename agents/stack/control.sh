#!/usr/bin/env bash
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
action="${1:-help}"
stack="${AZ_STACK_DIR:-$HOME/local-ai}"
stack="${stack/#\~\//$HOME/}"
[[ "$stack" == /* ]] || stack="$HOME/$stack"
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
install_docs='https://github.com/a-zcare/az-local-ai#local-ai-stack-optional'
missing() { printf '%s\n' "$*" >&2; return 3; }

case "$action" in
    help|-h|--help)
        cat <<HELP
az-agents stack init|start|all|restart|stop|status|logs
az-agents stack only-ollama|only-chat|images-async|images-stop|only-n8n|only-search|only-qdrant|only-litellm|only-mcp
Stack directory: $stack (configure AZ_STACK_DIR in az-agents config)
Setup: $install_docs
HELP
        exit 0 ;;
    init) exec python3 "$here/init.py" "$stack" ;;
    only-ollama) ;;
    profile-start|service-stop)
        case "${2:-}" in
            ollama)
                [[ $# == 2 ]] || exit 2
                if [[ "$action" == profile-start ]]; then
                    exec bash "$here/control.sh" only-ollama
                fi
                if systemctl is-active --quiet ollama; then
                    exec sudo -n systemctl stop ollama
                fi
                ! curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1
                exit $? ;;
            qdrant|searxng|open-webui|n8n|comfyui|litellm|mcp) ;;
            *) exit 2 ;;
        esac
        [[ $# == 2 && -d "$stack" ]] || exit 3
        cd -- "$stack" || exit 1
        stack="$(pwd -P)"
        export PATH="$stack/tools-env/bin:$PATH"
        ;;
    session-snapshot|session-stop|session-start)
        [[ -d "$stack" ]] || { [[ "$action" != session-start || $# == 1 ]]; exit $?; }
        cd -- "$stack" || exit 1
        stack="$(pwd -P)"
        export PATH="$stack/tools-env/bin:$PATH"
        ;;
    start|all|restart|stop|status|logs|only-chat|images-async|images-stop|only-n8n|only-search|only-qdrant|only-litellm|only-mcp)
        if [[ ! -d "$stack" ]]; then
            missing "Local AI stack is not installed. Run az-agents stack init in WSL. Setup: $install_docs"
            exit $?
        fi
        cd -- "$stack" || exit 1
        stack="$(pwd -P)"
        export PATH="$stack/tools-env/bin:$PATH"
        ;;
    *) printf 'Unknown stack action: %s\n' "$action" >&2; exit 2 ;;
esac

listeners() { ss -ltnH "sport = :$1" 2>/dev/null | grep -q .; }
ollama_start() {
    if command -v curl >/dev/null && curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
        return 0
    fi
    command -v ollama >/dev/null ||
        { missing 'Ollama is not installed. Install it from https://docs.ollama.com/linux and run ollama serve in WSL.'; return; }
    if systemctl is-active --quiet ollama 2>/dev/null || sudo -n systemctl start ollama 2>/dev/null; then
        return 0
    fi
    missing 'Ollama is installed but inactive. Run ollama serve, or sudo systemctl start ollama, in WSL.'
}

compose_configured() {
    [[ -f compose.yaml || -f compose.yml || -f docker-compose.yml || -f docker-compose.yaml ]]
}

compose() {
    if ! compose_configured; then
        missing "Docker services are not configured in $stack. Run az-agents stack init for a new stack. Setup: $install_docs"
        return
    fi
    local -a engine=(docker)
    if [[ "$action" == profile-start || "$action" == service-stop ]]; then
        engine=(env -u DOCKER_CONTEXT docker --host unix:///var/run/docker.sock)
    fi
    if ! "${engine[@]}" compose version >/dev/null 2>&1 || ! "${engine[@]}" info >/dev/null 2>&1; then
        missing 'Docker Engine or Compose is unavailable. Install Docker with Compose v2 and start the engine in WSL.'
        return
    fi
    "${engine[@]}" compose "$@"
}

compose_start() {
    local available service
    if (( $# )); then
        available=$(compose config --services) || return
        for service; do
            if ! grep -Fxq "$service" <<<"$available"; then
                missing "$service is not configured in this stack. Setup: $install_docs"
                return
            fi
        done
    fi
    compose up -d "$@"
}

native_start() {
    local name="$1" cli="$2" config="$3" key="$4" port="$5" pid="$6" log="$7"
    listeners "$port" && return 0
    if ! command -v "$cli" >/dev/null || [[ ! -s "$config" || ! -s "$key" ]]; then
        missing "$name is not installed or configured. Follow its setup steps: $install_docs"
        return
    fi
    mkdir -p logs || return
    case "$name" in
        LiteLLM)
            LITELLM_MASTER_KEY="$(<"$key")" nohup setsid "$cli" --config "$config" --host 127.0.0.1 --port "$port" \
                >"$log" 2>&1 </dev/null & ;;
        MCP)
            nohup setsid "$cli" --config "$config" --host 127.0.0.1 --port "$port" --api-key "$(<"$key")" \
                >"$log" 2>&1 </dev/null & ;;
    esac
    printf '%s\n' "$!" >"$pid"
}
mcp_start() { native_start MCP mcpo mcp/config.json mcp/api.key 8010 mcp/mcpo.pid logs/mcpo.log; }
litellm_start() { native_start LiteLLM litellm litellm/config.yaml litellm/api.key 4000 litellm/litellm.pid logs/litellm.log; }

comfy_unit() {
    [[ "$(systemctl --user show local-ai-comfyui.service -p WorkingDirectory --value 2>/dev/null)" == "$stack/ComfyUI" ]]
}
comfy_start() {
    listeners 8190 && return 0
    if comfy_unit; then
        systemctl --user start local-ai-comfyui.service
    elif [[ -f ComfyUI/main.py && -x ComfyUI/.venv/bin/python ]]; then
        mkdir -p logs || return
        nohup setsid ComfyUI/.venv/bin/python ComfyUI/main.py --listen 127.0.0.1 --port 8190 --lowvram \
            >logs/comfyui.log 2>&1 </dev/null &
        printf '%s\n' "$!" >logs/comfyui.pid
    else
        missing "ComfyUI is not installed. Install it in $stack/ComfyUI with a .venv. Setup: $install_docs"
    fi
}

stop_pid() {
    local file="$1" program="$2" pid args
    [[ -r "$file" ]] || return 0
    read -r pid <"$file"
    [[ "$pid" =~ ^[1-9][0-9]*$ && -O "/proc/$pid" ]] || return 0
    [[ "$(readlink "/proc/$pid/cwd")" == "$stack" ]] || return 0
    args=$(tr '\0' '\n' <"/proc/$pid/cmdline") || return 0
    if grep -Eq "(^|/)$program$" <<<"$args"; then
        kill -TERM "$pid" 2>/dev/null || return 0
        for _ in {1..30}; do
            [[ -e "/proc/$pid" && "$(ps -o stat= -p "$pid")" != Z* ]] || return 0
            sleep 0.1
        done
        printf '%s is still stopping. Try again shortly.\n' "$program" >&2
        return 1
    fi
}

comfy_stop() {
    local rc=0
    if comfy_unit; then systemctl --user stop local-ai-comfyui.service || rc=1; fi
    stop_pid logs/comfyui.pid main.py || rc=1
    if (( rc )); then return "$rc"; fi
    if [[ "${1:-}" == "stack" ]]; then return 0; fi
    for _ in {1..20}; do
        listeners 8190 || return 0
        sleep 0.1
    done
    if listeners 8190; then
        echo 'ComfyUI is still listening on port 8190. Stop it from the terminal or service that started it.' >&2
        return 1
    fi
}

session_snapshot() {
    local services service
    if compose_configured; then
        services=$(compose ps --status running --services) || return
        while IFS= read -r service; do
            if [[ -n "$service" ]]; then printf 'compose:%s\n' "$service"; fi
        done <<<"$services"
    fi
    if listeners 8190; then echo 'comfyui'; fi
    if listeners 4000; then echo 'litellm'; fi
    if listeners 8010; then echo 'mcp'; fi
}

session_start() {
    local service rc=0
    local -a containers=() native=()
    for service; do
        case "$service" in
            comfyui|litellm|mcp) native+=("$service") ;;
            compose:*)
                service="${service#compose:}"
                [[ "$service" =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]] || return 2
                containers+=("$service") ;;
            *) return 2 ;;
        esac
    done
    if (( ${#containers[@]} )); then compose start "${containers[@]}" || return; fi
    for service in "${native[@]}"; do
        case "$service" in
            comfyui) comfy_start 9>&- || rc=1 ;;
            litellm) litellm_start 9>&- || rc=1 ;;
            mcp) mcp_start 9>&- || rc=1 ;;
        esac
    done
    return "$rc"
}

session_stop() {
    local rc=0 port
    comfy_stop stack || rc=1
    stop_pid litellm/litellm.pid litellm || rc=1
    stop_pid mcp/mcpo.pid mcpo || rc=1
    if compose_configured; then compose stop -t 20 || rc=1; fi
    for port in 8190 4000 8010; do
        if listeners "$port"; then
            printf 'Port %s is still in use. Stop the unmanaged service or retry after it exits.\n' "$port" >&2
            rc=1
        fi
    done
    return "$rc"
}

stop_stack() {
    local rc=0 part=0 model
    local models=("${QWEN_MODEL:-qwen3.5:9b}" bge-m3:latest)
    if [[ ! -f .az-stack ]]; then models+=(qwen3-dev:latest); fi
    comfy_stop stack || rc=1
    stop_pid litellm/litellm.pid litellm || rc=1
    stop_pid mcp/mcpo.pid mcpo || rc=1
    compose stop -t 20 || part=$?
    if command -v ollama >/dev/null; then
        for model in "${models[@]}"; do
            timeout 15s ollama stop "$model" >/dev/null 2>&1 || true
        done
    fi
    (( part == 0 )) || rc=$part
    return "$rc"
}

# Serialize mutations per stack directory. Diagnostics never create files.
case "$action" in
    only-ollama|status|logs) ;;
    *)
        umask 077
        mkdir -p logs || exit 1
        exec 9>logs/control.lock
        flock -w 30 9 || { echo 'Another stack action is running. Try again shortly.' >&2; exit 1; }
        ;;
esac

case "$action" in
    status)
        echo '===== DOCKER ====='
        compose ps
        echo '===== OLLAMA ====='
        if command -v ollama >/dev/null; then ollama ps; else echo 'Ollama CLI is unavailable. See https://docs.ollama.com/linux'; fi
        echo '===== RAM ====='
        free -h
        if command -v nvidia-smi >/dev/null; then echo '===== GPU ====='; nvidia-smi; fi
        echo '===== PORTS ====='
        ss -ltnH | awk '$4 ~ /:(3001|4000|5678|6333|8010|8190|8888|11434)$/'
        ;;
    logs)
        echo '===== DOCKER ====='
        compose logs --tail=20
        for file in logs/mcpo.log logs/litellm.log logs/comfyui.log ComfyUI/comfyui.log; do
            if [[ -r "$file" ]]; then printf '===== %s =====\n' "$file"; tail -n 20 "$file"; fi
        done
        ;;
    session-snapshot) session_snapshot ;;
    session-stop) session_stop ;;
    session-start) shift; session_start "$@" ;;
    stop) stop_stack ;;
    only-ollama) ollama_start ;;
    profile-start)
        case "$2" in
            comfyui) comfy_start 9>&- ;;
            litellm) litellm_start 9>&- ;;
            mcp) mcp_start 9>&- ;;
            *) compose up -d --no-deps --no-recreate --no-build --pull never "$2" ;;
        esac
        ;;
    service-stop)
        case "$2" in
            comfyui) comfy_stop ;;
            litellm) stop_pid litellm/litellm.pid litellm && ! listeners 4000 ;;
            mcp) stop_pid mcp/mcpo.pid mcpo && ! listeners 8010 ;;
            *) compose stop -t 20 "$2" ;;
        esac
        ;;
    only-n8n) compose_start n8n ;;
    only-search) compose_start searxng ;;
    only-qdrant) compose_start qdrant ;;
    only-mcp) mcp_start 9>&- ;;
    only-litellm) ollama_start && litellm_start 9>&- ;;
    images-async) comfy_start 9>&- ;;
    images-stop) comfy_stop ;;
    only-chat)
        ollama_start || exit $?
        if [[ -f .az-stack ]]; then
            compose_start open-webui
        else
            compose_start open-webui qdrant searxng && mcp_start 9>&-
        fi
        ;;
    start|all|restart)
        if [[ "$action" == restart ]]; then stop_stack || exit $?; fi
        rc=0
        ollama_start || rc=$?
        compose_start || rc=$?
        if command -v litellm >/dev/null && [[ -s litellm/api.key ]]; then
            litellm_start 9>&- || rc=$?
        else
            echo 'AZ_STACK_SKIP=LiteLLM'
        fi
        if command -v mcpo >/dev/null && [[ -s mcp/api.key ]]; then
            mcp_start 9>&- || rc=$?
        else
            echo 'AZ_STACK_SKIP=MCP'
        fi
        if [[ "$action" == all ]]; then comfy_start 9>&- || rc=$?; fi
        exit "$rc"
        ;;
esac
