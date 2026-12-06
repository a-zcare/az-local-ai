#!/usr/bin/env bash
# az-agents: запуск Claude Code, Codex и локального Qwen (Ollama) в WSL
# с автопереключением при исчерпании лимитов и сохранением состояния в .az/HANDOFF.md.
#
#   az-agents auto   [--full] [--dir DIR] [--prompt TEXT]   Claude -> Codex -> Qwen -> снова Claude
#   az-agents run    AGENT [--full] [--dir DIR] [--prompt TEXT]
#   az-agents limits [--probe]          известные лимиты и проверка авторизации без генерации
#   az-agents local  on|off|status      локальный ИИ: включить/выключить (выгрузить модели)
#   az-agents reorg  [status]           реорганизация GitHub (runner из ~/az-runner)
#   az-agents stack help                optional local services
#   az-agents auth                      check sign-in status
#   az-agents config                    показать настройки
#   az-agents status [--json]           services, agents, runners and profile as JSON
#   az-agents stop-all|resume-all       save or restore queues and local services
#   az-agents agents status|save|order|preferences   shared registry (JSON)
#   az-agents accounts status|save-key|remove-key|auth  account status and credentials
#   az-agents update list|check|apply TAG|rollback ID   web launcher updates (JSON)
#   az-agents profile list|enable|switch|create|copy|edit|delete   Launcher profiles (JSON)
#   az-agents backup list|status|configure|run|verify|restore|prune   Local snapshots (JSON)
#   az-agents doctor check|fix FIX [--confirmed]|report   Doctor checks, fixes, support ZIP (JSON)
#   az-agents setup check|install STEP|connect STEP   setup status and terminal plans (JSON)
#   az-agents task|schedule|decisions ACTION   Launcher control (JSON)
#   az-agents mcp [install --target claude|codex|all]   Local MCP over stdio
#   az-agents runner-window ACTION     Runner section commands, JSON on stdin/stdout
#   az-agents runner pause|resume       pause or resume every runner queue (RUNNER_HOMES)
#   az-agents ui serve|url|status|stop  new web launcher on 127.0.0.1 with a token
#   az-agents plan --text T|--file F [--repo DIR] [--no-model] [--yes]  request -> confirmed queue
#   az-agents queue list|show|edit|move|priority|remove|pause|resume [TASK]
#   az-agents handoff TASK --to EXECUTOR [--reason T] [--next T]   one executor per task
#   az-agents scenario list|show|run|save [NAME]   stage pipelines (scenarios/*.yaml)
#   az-agents kit configure PATH|where|<azkit command>   AZ Agent Kit engine (route, context, profiles, memory, evaluate)
#   az-agents executors list|set ID key=value      model registry, roles, priority
#   az-agents inbox list|answer TASK yes|no        questions waiting for confirmation
set -uo pipefail

case "${1:-}" in
  mcp|task|schedule|decisions)
    export PATH="$PATH:$HOME/.local/bin"
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
    center_root="${AZ_CENTER_ROOT:-}"
    if [[ -z "$center_root" ]]; then
      if [[ -f "$script_dir/launcher_control.py" ]]; then
        center_root="$script_dir/.."
      else
        center_root="$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")"
      fi
    fi
    exec python3 "$center_root/agents/launcher_control.py" "$@" ;;
esac

# Launcher updates use the separate web installation and do not load runner settings.
if [[ "${1:-}" == update ]]; then
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/updates.py" "${@:2}"
fi

# Profiles never load the runner shell configuration or create queue directories.
if [[ "${1:-}" == profile || "${1:-}" == profiles ]]; then
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/profiles.py" "${@:2}"
fi

# AZ Agent Kit engine from a checkout the user configured; never from fetched skill sources.
if [[ "${1:-}" == kit ]]; then
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/kit_engine.py" "${@:2}"
fi

# Backups use their own settings and never source the runner shell configuration.
if [[ "${1:-}" == backup ]]; then
  PATH="$PATH:$HOME/.local/bin"; export PATH
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/backups.py" "${@:2}"
fi

# Doctor checks are read-only; fixes are looked up again before they run.
if [[ "${1:-}" == doctor ]]; then
  PATH="$PATH:$HOME/.local/bin"; export PATH
  unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN OPENAI_API_KEY OPENAI_BASE_URL ANTHROPIC_BASE_URL DEEPSEEK_API_KEY CLAUDECODE
  unset GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/doctor.py" "${@:2}"
fi

# Setup check is side-effect-free and does not load the runner configuration.
if [[ "${1:-}" == setup ]]; then
  PATH="$PATH:$HOME/.local/bin"; export PATH
  unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN OPENAI_API_KEY OPENAI_BASE_URL ANTHROPIC_BASE_URL DEEPSEEK_API_KEY CLAUDECODE
  unset GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN
  center_root="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
  exec python3 "$center_root/agents/setup_wizard.py" "${@:2}"
fi

CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/az-agents"
CONF="$CONF_DIR/config"
# Состояние лимитов общее с az-agent-runner: оба знают, кто сейчас на паузе.
export RUNNER_HOME="${RUNNER_HOME:-$HOME/az-runner}"
STATE_DIR="$RUNNER_HOME/state"
LOG_DIR="${AZ_LOG_DIR:-$HOME/.local/state/az-agents/logs}"
mkdir -p "$CONF_DIR" "$STATE_DIR" "$LOG_DIR"
[ -f "$CONF" ] || cat > "$CONF" <<'EOF'
# Настройки az-agents
LOCAL_AI=off                # on: Qwen участвует в авто-режиме; off: только Claude и Codex
QWEN_MODEL=qwen3.5:9b
QWEN_CODEX_HOME=$HOME/.codex-qwen   # отдельный лёгкий профиль Codex для Qwen (маленький контекст)
COOLDOWN_SEC=1800           # через сколько снова пробовать агента после лимита
EOF
# shellcheck disable=SC1090
. "$CONF"
LOCAL_AI="${LOCAL_AI:-off}"
QWEN_MODEL="${QWEN_MODEL:-qwen3.5:9b}"
QWEN_CODEX_HOME="${QWEN_CODEX_HOME:-$HOME/.codex-qwen}"
export COOLDOWN_SEC="${COOLDOWN_SEC:-1800}"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) PATH="$PATH:$HOME/.local/bin" ;; esac; export PATH
[ -s "$HOME/.nvm/nvm.sh" ] && . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1

CENTER_ROOT="${AZ_CENTER_ROOT:-$(cat "$HOME/.local/bin/az-center-root" 2>/dev/null || printf '%s' "$HOME/dev/az-local-ai")}"
RUNNER="$CENTER_ROOT/agents/runner.py"
export AZ_STACK_DIR="${AZ_STACK_DIR:-$HOME/local-ai}"
export QWEN_MODEL
REGISTRY="$CENTER_ROOT/agents/agent_registry.py"
say() { printf '[az-agents] %s\n' "$*" >&2; }

cmd_setting() {
  local key="${1:-}" value="${2:-}" tmp
  case "$key:$value" in
    LOCAL_AI:on|LOCAL_AI:off) ;;
    CLAUDE_ENABLED:on|CLAUDE_ENABLED:off|CODEX_ENABLED:on|CODEX_ENABLED:off|AUTO_SWITCH:on|AUTO_SWITCH:off) ;;
    AGENT_ORDER:*)
      AGENT_ORDER="$value" python3 "$RUNNER" --order >/dev/null || return ;;
    *) say "Invalid setting"; return 2 ;;
  esac
  tmp=$(mktemp "$CONF_DIR/config.XXXXXXXX") || return
  awk -v key="$key" -v value="$value" '$0 !~ "^"key"=" {print} END {print key"="value}' "$CONF" > "$tmp" &&
    mv -f "$tmp" "$CONF"
}

project_lock() {
  local dir lock
  dir=$(realpath "$1") || return
  lock=$(printf %s "$dir" | sha256sum)
  exec 9>"$STATE_DIR/project-${lock%% *}.lock"
  flock -n 9 || { say "An agent is already working in this project"; return 1; }
}

handoff() {  # $1=dir $2=from $3=reason $4=transcript $5=prompt
  local d=$1 f="$1/.az/HANDOFF.md"
  mkdir -p "$d/.az"
  if git -C "$d" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    local ex; ex=$(git -C "$d" rev-parse --git-path info/exclude); case "$ex" in /*) ;; *) ex="$d/$ex" ;; esac
    grep -qx '.az/' "$ex" 2>/dev/null || echo '.az/' >> "$ex"
  fi
  {
    echo
    echo "## $(date '+%F %T') — $2 остановлен: $3"
    [ -n "$5" ] && { echo "Исходная задача:"; echo '```'; echo "$5"; echo '```'; }
    if git -C "$d" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      echo "Git: ветка $(git -C "$d" branch --show-current), HEAD $(git -C "$d" rev-parse --short HEAD 2>/dev/null)"
      echo '```'; git -C "$d" status --short | head -40; git -C "$d" diff --stat | tail -3; echo '```'
    fi
    if [ -s "$4" ]; then
      printf 'Локальный журнал: %s\n' "$4"
    fi
  } >> "$f"
}

# The monitor reads the streamed terminal output and never sends a model request.
run_session() {
  local agent=$1 full=$2 dir=$3 prompt=$4 logfile rc child watcher
  logfile=$(mktemp "$LOG_DIR/$(date +%Y%m%d-%H%M%S)-$agent.XXXXXXXX.log") || return
  cd "$dir" || return 1
  python3 "$REGISTRY" launch "$agent" "$full" "$prompt" "$logfile" </dev/tty >/dev/tty &
  child=$!
  (
    while kill -0 "$child" 2>/dev/null; do
      if python3 "$RUNNER" --observe "$agent" "$logfile" 0; then
        kill -TERM "$child" 2>/dev/null || true
        break
      fi
      sleep 2
    done
  ) &
  watcher=$!
  wait "$child"; rc=$?
  kill "$watcher" 2>/dev/null || true
  wait "$watcher" 2>/dev/null || true
  if python3 "$RUNNER" --observe "$agent" "$logfile" "$rc"; then
    handoff "$dir" "$agent" "переключение агента" "$logfile" "$prompt"
    return 10
  fi
  return "$rc"
}

cmd_auto() {
  local full=$1 dir=$2 prompt=$3 a next rc order max attempts=0 tried=" "
  max=$(python3 "$REGISTRY" auto-attempts) || return
  while (( attempts < max )); do
    order=$(python3 "$REGISTRY" auto-order "$LOCAL_OK" "$STATE_DIR") || return
    next=
    for a in $order; do
      [[ "$tried" != *" $a "* ]] || continue
      next=$a
      break
    done
    if [[ -z "$next" ]]; then
      if ! python3 "$REGISTRY" auto-switch; then
        say "Configured agent unavailable"
        return 3
      fi
      say "Подходящие агенты недоступны. Повтор через 30 секунд."
      tried=" "
      sleep 30
      continue
    fi
    tried+="$next "
    (( attempts += 1 ))
    say "Агент $next, проект $dir"
    run_session "$next" "$full" "$dir" "$prompt"; rc=$?
    [[ "$rc" == 10 ]] && python3 "$REGISTRY" auto-switch || return "$rc"
    prompt="Продолжи задачу из .az/HANDOFF.md. Проверь STATE.md, ledger и git diff."
  done
  say "Достигнут максимум попыток"
  return 3
}

cmd_limits() {
  python3 "$RUNNER" --status | sed -n '/^[a-z][a-z0-9-]*:/p'
  if [[ "$1" == 1 ]]; then
    echo "Claude auth:"
    if command -v claude >/dev/null; then
      timeout 12 claude auth status 2>/dev/null | python3 -c 'import json,sys; data=json.load(sys.stdin); print("authorized" if data.get("loggedIn") else "not authorized")' 2>/dev/null || echo "unknown"
    else echo "CLI missing"; fi
    echo "Codex auth:"
    if command -v codex >/dev/null; then timeout 12 codex login status 2>&1 || true; else echo "CLI missing"; fi
  fi
  if [[ "$LOCAL_AI" == off ]]; then echo "qwen: выключен"
  elif python3 "$RUNNER" --qwen-ready; then echo "qwen: модель установлена"
  else echo "qwen: Ollama или модель недоступны"; fi
}

cmd_local() {
  case "${1:-status}" in
    on)  cmd_setting LOCAL_AI on || return
         echo "Локальный ИИ включён (Qwen участвует в авто-режиме)." ;;
    off) cmd_setting LOCAL_AI off || return
         if [[ "$KEEP_SERVICES" == 0 ]]; then
         for m in $(ollama ps 2>/dev/null | awk 'NR>1{print $1}'); do timeout 15 ollama stop "$m" >/dev/null 2>&1; done
         [ -x "$CENTER_ROOT/agents/stack/control.sh" ] && "$CENTER_ROOT/agents/stack/control.sh" stop >/dev/null 2>&1
         fi
         echo "Локальный ИИ выключен для новых запусков." ;;
    *)   echo "LOCAL_AI=$LOCAL_AI"; ollama ps 2>/dev/null || true ;;
  esac
}

cmd_aider() {
  local dir="$1" instructions
  project_lock "$dir" || return
  instructions=$(python3 "$CENTER_ROOT/agents/skill_kit.py" preview --project "$dir" --provider aider) || return
  systemctl is-active --quiet ollama || sudo -n systemctl start ollama || return
  cd "$dir" || return
  export OLLAMA_API_BASE=http://127.0.0.1:11434
  if [[ -z "$instructions" ]]; then
    exec aider --model "ollama_chat/$QWEN_MODEL" --no-git
  fi
  local file
  file=$(mktemp --suffix=.md) || return
  printf '%s\n' "$instructions" > "$file"
  aider --model "ollama_chat/$QWEN_MODEL" --no-git --read "$file"
  local rc=$?
  rm -f "$file"
  return "$rc"
}

cmd_reorg() {
  local r="$HOME/az-runner"
  [ -x "$r/az-agent-runner.sh" ] || { echo "runner не установлен в $r"; return 1; }
  if [ "${1:-}" = status ]; then "$r/az-agent-runner.sh" --status; echo; tail -n 15 "$r/logs/runner.log" 2>/dev/null; return; fi
  exec "$r/start.sh"
}

# ---------- разбор аргументов ----------
sub="${1:-help}"; shift || true
raw_args=("$@")
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN OPENAI_API_KEY OPENAI_BASE_URL ANTHROPIC_BASE_URL DEEPSEEK_API_KEY CLAUDECODE
if [[ "$sub" == stop-all || "$sub" == resume-all ]]; then
  exec python3 "$CENTER_ROOT/agents/session.py" "$sub" "${raw_args[@]}"
fi
case "$sub" in
  agents) exec python3 "$REGISTRY" "${raw_args[@]}" ;;
  models) exec python3 "$CENTER_ROOT/agents/models.py" "${raw_args[@]}" ;;
  accounts) exec python3 "$CENTER_ROOT/agents/accounts.py" "${raw_args[@]}" ;;
  runner-window) exec python3 "$CENTER_ROOT/agents/runner_window.py" "${raw_args[@]}" ;;
  plan|queue|handoff|scenario|executors|inbox)
    exec python3 "$CENTER_ROOT/agents/pipelines.py" "$sub" "${raw_args[@]}" ;;
esac
if [[ "$sub" == runner ]]; then
    case "${raw_args[0]:-}" in
      status) exec python3 "$RUNNER" --status ;;
      pause-one) exec python3 "$RUNNER" pause ;;
      resume-one) exec python3 "$RUNNER" resume ;;
      stop-one) exec python3 "$CENTER_ROOT/agents/session.py" stop-runner ;;
      retry)
        if [[ "${#raw_args[@]}" != 2 ]]; then say "Usage: az-agents runner retry TASK"; exit 2; fi
        exec python3 "$RUNNER" retry "--task=${raw_args[1]}" ;;
    esac
fi
FULL=0; LOCAL_OK=0; KEEP_SERVICES=0; DIR="$HOME"; PROMPT=""; PROBE=0; POS=()
while [ $# -gt 0 ]; do
  case $1 in
    --full) FULL=1 ;; --safe) FULL=0 ;;
    --dir) DIR=$2; shift ;; --prompt) PROMPT=$2; shift ;;
    --probe) PROBE=1 ;;
    --local-ok) LOCAL_OK=1 ;;
    --keep-services) KEEP_SERVICES=1 ;;
    *) POS+=("$1") ;;
  esac; shift
done
DIR="${DIR/#\~/$HOME}"
[ -d "$DIR" ] || { echo "Папка не найдена: $DIR"; exit 1; }

if [[ "$sub" == skills ]]; then
  exec python3 "$CENTER_ROOT/agents/skill_kit.py" "${raw_args[@]}"
fi
case $sub in
  status) exec python3 "$CENTER_ROOT/agents/status.py" --json ;;
  runner)
    case "${POS[0]:-}" in pause|resume) ;; *) say "Usage: az-agents runner pause|resume"; exit 2 ;; esac
    rc=0
    while IFS= read -r home; do
      [[ -n "$home" ]] || continue
      RUNNER_HOME="$home" python3 "$RUNNER" "${POS[0]}" || rc=1
      printf '%s: %s\n' "${home/#$HOME/\~}" "${POS[0]}d"
    done < <(python3 "$CENTER_ROOT/agents/status.py" --runner-homes)
    exit "$rc" ;;
  ui) exec python3 "$CENTER_ROOT/launcher/web/server.py" "${POS[@]:-serve}" ;;
  auto)   project_lock "$DIR" && cmd_auto "$FULL" "$DIR" "$PROMPT" ;;
  run)    a="${POS[0]:-claude}"
          if [[ "$a" == qwen ]] && python3 "$REGISTRY" local-enabled && ! python3 "$RUNNER" --qwen-ready; then
            systemctl is-active --quiet ollama || sudo -n systemctl start ollama
            python3 "$RUNNER" --qwen-ready || { say "Ollama or the configured model is unavailable"; exit 1; }
          fi
          project_lock "$DIR" && cd "$DIR" && exec python3 "$REGISTRY" launch "$a" "$FULL" "$PROMPT" ;;
  aider) cmd_aider "$DIR" ;;
  setting) cmd_setting "${POS[@]}" ;;
  limits|auth) [[ "$sub" != auth ]] || PROBE=1; cmd_limits "$PROBE" ;;
  stack)
    if [[ ! -x "$CENTER_ROOT/agents/stack/control.sh" ]]; then
      say "Stack controller is unavailable. Re-run the AZ AI Center installer."
      exit 3
    fi
    exec bash "$CENTER_ROOT/agents/stack/control.sh" "${POS[@]}" ;;
  uninstall) exec bash "$CENTER_ROOT/agents/install.sh" --uninstall ;;
  local)  cmd_local "${POS[0]:-status}" ;;
  reorg)  cmd_reorg "${POS[0]:-}" ;;
  config) cat "$CONF" ;;
  *)      sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
