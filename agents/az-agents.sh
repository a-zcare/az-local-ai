#!/usr/bin/env bash
# az-agents: запуск Claude Code, Codex и локального Qwen (Ollama) в WSL
# с автопереключением при исчерпании лимитов и сохранением состояния в .az/HANDOFF.md.
#
#   az-agents auto   [--full] [--dir DIR] [--prompt TEXT]   Claude -> Codex -> Qwen -> снова Claude
#   az-agents run    claude|codex|qwen [--full] [--dir DIR] [--prompt TEXT]
#   az-agents limits [--probe]          состояние лимитов (--probe: реальный короткий запрос)
#   az-agents local  on|off|status      локальный ИИ: включить/выключить (выгрузить модели)
#   az-agents reorg  [status]           реорганизация GitHub (runner из ~/az-runner)
#   az-agents config                    показать настройки
set -uo pipefail

CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/az-agents"
CONF="$CONF_DIR/config"
# Состояние лимитов общее с az-agent-runner: оба знают, кто сейчас на паузе.
STATE_DIR="${AZ_STATE_DIR:-$HOME/az-runner/state}"
LOG_DIR="${AZ_LOG_DIR:-$HOME/.local/state/az-agents/logs}"
mkdir -p "$CONF_DIR" "$STATE_DIR" "$LOG_DIR"
[ -f "$CONF" ] || cat > "$CONF" <<'EOF'
# Настройки az-agents
LOCAL_AI=on                 # on: Qwen участвует в авто-режиме; off: только Claude и Codex
ORDER="claude codex qwen"   # порядок предпочтения в авто-режиме
QWEN_MODEL=qwen3.5:9b
QWEN_CODEX_HOME=$HOME/.codex-qwen   # отдельный лёгкий профиль Codex для Qwen (маленький контекст)
COOLDOWN_SEC=1800           # через сколько снова пробовать агента после лимита
SWITCH_BACK=on              # когда работает Qwen, проверять и возвращаться к Claude/Codex
SWITCH_BACK_CHECK_SEC=900
EOF
# shellcheck disable=SC1090
. "$CONF"
LOCAL_AI="${LOCAL_AI:-on}"; ORDER="${ORDER:-claude codex qwen}"; QWEN_MODEL="${QWEN_MODEL:-qwen3.5:9b}"
QWEN_CODEX_HOME="${QWEN_CODEX_HOME:-$HOME/.codex-qwen}"; COOLDOWN_SEC="${COOLDOWN_SEC:-1800}"
SWITCH_BACK="${SWITCH_BACK:-on}"; SWITCH_BACK_CHECK_SEC="${SWITCH_BACK_CHECK_SEC:-900}"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) PATH="$PATH:$HOME/.local/bin" ;; esac; export PATH
[ -s "$HOME/.nvm/nvm.sh" ] && . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1

# Сообщения о лимите в интерактивном режиме. Узкие, чтобы не срабатывать на обычный текст.
LIMIT_RE_claude="${LIMIT_RE_claude:-(usage limit reached|hit your (session |weekly |opus |usage )?limit|limit reached [·∙•] resets|Claude AI usage limit|out of (extra )?usage)}"
LIMIT_RE_codex="${LIMIT_RE_codex:-(hit your usage limit|usage limit has been reached|rate limit reached for|quota exceeded)}"
LIMIT_RE_qwen='(?!)'   # у локальной модели лимитов нет

now() { date +%s; }
say() { printf '\033[1;36m[az-agents]\033[0m %s\n' "$*" >&2; }
blocked_until() { cat "$STATE_DIR/$1.blocked" 2>/dev/null || echo 0; }
is_blocked() { [ "$(now)" -lt "$(blocked_until "$1")" ]; }
block() { echo $(( $(now) + COOLDOWN_SEC )) > "$STATE_DIR/$1.blocked"; }
unblock() { rm -f "$STATE_DIR/$1.blocked"; }
fmt_time() { date -d "@$1" '+%H:%M %d.%m'; }
strip_ansi() { sed -E 's/\x1b\[[0-9;?]*[ -\/]*[@-~]//g; s/\x1b\][^\x07]*(\x07|\x1b\\)//g; s/\r/\n/g' | tr -d '\000-\010\013\014\016-\037'; }

agent_enabled() { [ "$1" != qwen ] || [ "$LOCAL_AI" = on ]; }

# Команда интерактивного агента в виде массива
build_cmd() {  # $1=agent $2=full(0|1) $3=prompt
  local a=$1 full=$2 p=$3
  CMD=()
  case $a in
    claude) CMD=(claude); [ "$full" = 1 ] && CMD+=(--dangerously-skip-permissions) ;;
    codex)  CMD=(codex);  [ "$full" = 1 ] && CMD+=(--dangerously-bypass-approvals-and-sandbox) ;;
    qwen)   CMD=(env "CODEX_HOME=$QWEN_CODEX_HOME" codex --oss --local-provider ollama -m "$QWEN_MODEL")
            [ "$full" = 1 ] && CMD+=(--dangerously-bypass-approvals-and-sandbox) ;;
    *) echo "неизвестный агент: $a" >&2; return 1 ;;
  esac
  [ -n "$p" ] && CMD+=("$p")
  return 0
}

# Короткий реальный запрос: 0 = доступен, 2 = лимит, 1 = другая ошибка
probe() {
  local a=$1 out rc re
  case $a in
    claude) out=$(cd /tmp && timeout 90 claude -p --max-turns 1 "Reply with one word: ok" 2>&1); rc=$? ;;
    codex)  out=$(cd /tmp && timeout 120 codex exec --skip-git-repo-check "Reply with one word: ok" 2>&1); rc=$? ;;
    qwen)   curl -sf -m 5 http://127.0.0.1:11434/api/tags | grep -q "\"${QWEN_MODEL}\"" && return 0 || return 1 ;;
  esac
  re="LIMIT_RE_$a"; re="${!re}"
  if grep -Eiq "$re|usage limit|rate limit|429" <<<"$out"; then return 2; fi
  [ "$rc" -eq 0 ] && return 0 || return 1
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
      echo "Последний вывод $2 (хвост):"; echo '```'
      strip_ansi < "$4" | grep -v '^[[:space:]]*$' | tail -n 60
      echo '```'
    fi
  } >> "$f"
}

# Фоновый наблюдатель: ловит сообщение о лимите в новом выводе, подтверждает его коротким
# запросом (чтобы не сработать на обычный текст) и закрывает агента.
watch_session() {  # $1=agent $2=log $3=pid оболочки, запустившей script $4=flag-file
  local a=$1 log=$2 wpid=$3 flag=$4 re pos=0 size last_check b; re="LIMIT_RE_$a"; re="${!re}"
  last_check=$(now)
  sleep 5
  while kill -0 "$wpid" 2>/dev/null; do
    size=$(stat -c %s "$log" 2>/dev/null || echo 0)
    if [ "$a" != qwen ] && [ "$size" -gt "$pos" ]; then
      if tail -c +"$((pos + 1))" "$log" | strip_ansi | grep -Eiq "$re"; then
        sleep 2; probe "$a"
        if [ $? -eq 2 ]; then echo limit > "$flag"; kill_agent "$wpid"; return; fi
      fi
      pos=$size
    fi
    if [ "$a" = qwen ] && [ "$SWITCH_BACK" = on ] && [ $(( $(now) - last_check )) -ge "$SWITCH_BACK_CHECK_SEC" ]; then
      last_check=$(now)
      for b in $ORDER; do
        [ "$b" = qwen ] && break
        is_blocked "$b" && continue
        if probe "$b"; then unblock "$b"; echo "back:$b" > "$flag"; kill_agent "$wpid"; return; fi
        block "$b"
      done
    fi
    sleep 4
  done
}
kill_agent() {  # завершить процесс агента внутри script
  local s; for s in $(pgrep -P "$1" -x script); do pkill -TERM -P "$s"; done
  sleep 3
  for s in $(pgrep -P "$1" -x script); do pkill -KILL -P "$s"; done
}

run_session() {  # $1=agent $2=full $3=dir $4=prompt ; печатает "исход|лог": done|limit|back:<agent>
  local a=$1 full=$2 d=$3 p=$4 log flag wpid
  build_cmd "$a" "$full" "$p" || return 1
  log="$LOG_DIR/$(date +%Y%m%d-%H%M%S)-$a.log"; flag=$(mktemp); : > "$log"
  cd "$d" || return 1
  local me=$BASHPID   # до "&": в фоновой команде $BASHPID был бы уже PID наблюдателя
  watch_session "$a" "$log" "$me" "$flag" & wpid=$!
  script -qfec "$(printf '%q ' "${CMD[@]}")" "$log" </dev/tty >/dev/tty 2>&1
  kill "$wpid" 2>/dev/null; wait "$wpid" 2>/dev/null
  local res; res=$(cat "$flag"); rm -f "$flag"
  if [ -z "$res" ] && [ "$a" != qwen ]; then   # закрыли вручную: не из-за лимита ли?
    local re="LIMIT_RE_$a"
    if tail -c 4000 "$log" | strip_ansi | grep -Eiq "${!re}"; then probe "$a"; [ $? -eq 2 ] && res=limit; fi
  fi
  echo "${res:-done}|$log"
}

pick() {  # первый доступный по ORDER
  local a r
  for a in $ORDER; do
    agent_enabled "$a" || continue
    is_blocked "$a" && continue
    if [ -s "$STATE_DIR/$a.blocked" ]; then   # пауза истекла: проверить по-настоящему
      say "проверяю, вернулся ли лимит у $a…"; probe "$a"; r=$?
      [ $r -eq 2 ] && { block "$a"; say "$a: лимит ещё не восстановился"; continue; }
      unblock "$a"
    fi
    echo "$a"; return 0
  done
  return 1
}

cmd_auto() {
  local full=$1 d=$2 p=$3 a res cont=0 prev=""
  say "Авто-режим в $d. Порядок: $ORDER (локальный ИИ: $LOCAL_AI). Полные права: $([ "$full" = 1 ] && echo да || echo нет)"
  while true; do
    if ! a=$(pick); then
      local t=0 b; for b in $ORDER; do agent_enabled "$b" || continue; u=$(blocked_until "$b"); { [ $t -eq 0 ] || [ "$u" -lt $t ]; } && t=$u; done
      handoff "$d" "${prev:-авто-режим}" "все агенты на лимите, ждём до $(fmt_time "$t")" "" "$p"
      say "Все агенты на лимите. Состояние сохранено в $d/.az/HANDOFF.md."
      say "Жду до $(fmt_time "$t") (Ctrl+C — выйти, позже продолжите тем же ярлыком)."
      while [ "$(now)" -lt "$t" ]; do sleep 30; done
      continue
    fi
    local prompt="$p"
    if [ $cont -eq 1 ]; then
      prompt="Это продолжение работы: предыдущий агент ($prev) остановлен. Прочитай последнюю запись в .az/HANDOFF.md — там исходная задача, состояние git и последний вывод. Проверь git status и git diff, не повторяй уже сделанное и продолжай с места остановки."
    fi
    say "Запускаю $a$([ $cont -eq 1 ] && echo " (продолжение после $prev)")"
    res=$(run_session "$a" "$full" "$d" "$prompt"); LAST_LOG=${res#*|}; res=${res%%|*}
    case $res in
      limit)  block "$a"; handoff "$d" "$a" "лимит (следующая попытка после $(fmt_time "$(blocked_until "$a")"))" "$LAST_LOG" "$p"
              say "$a: лимит. Состояние сохранено, переключаюсь…"; prev=$a; cont=1 ;;
      back:*) handoff "$d" "$a" "${res#back:} снова доступен, возвращаюсь" "$LAST_LOG" "$p"
              say "${res#back:} снова доступен — возвращаюсь к нему"; prev=$a; cont=1 ;;
      *)      say "$a завершён. Выход из авто-режима."; return 0 ;;
    esac
  done
}

cmd_limits() {
  local probe_now=$1 a r
  for a in claude codex qwen; do
    if [ "$a" = qwen ]; then
      if [ "$LOCAL_AI" != on ]; then echo "qwen:   выключен (локальный ИИ off)"; continue; fi
      probe qwen && echo "qwen:   доступен ($QWEN_MODEL, локально, без лимитов)" || echo "qwen:   Ollama или модель $QWEN_MODEL недоступны"
      continue
    fi
    if [ "$probe_now" = 1 ]; then
      probe "$a"; r=$?
      case $r in 0) unblock "$a"; echo "$a: доступен (проверено запросом)";; 2) block "$a"; echo "$a: ЛИМИТ (проверено), повтор после $(fmt_time "$(blocked_until "$a")")";; *) echo "$a: ошибка запуска (вход выполнен? сеть?)";; esac
    elif is_blocked "$a"; then echo "$a: на паузе после лимита до $(fmt_time "$(blocked_until "$a")")"
    else echo "$a: доступен (по последним данным)"; fi
  done
}

cmd_local() {
  case "${1:-status}" in
    on)  sed -i 's/^LOCAL_AI=.*/LOCAL_AI=on                 # on: Qwen участвует в авто-режиме; off: только Claude и Codex/' "$CONF"
         systemctl is-active --quiet ollama || sudo systemctl start ollama
         echo "Локальный ИИ включён (Qwen участвует в авто-режиме)." ;;
    off) sed -i 's/^LOCAL_AI=.*/LOCAL_AI=off                # on: Qwen участвует в авто-режиме; off: только Claude и Codex/' "$CONF"
         for m in $(ollama ps 2>/dev/null | awk 'NR>1{print $1}'); do timeout 15 ollama stop "$m" >/dev/null 2>&1; done
         [ -x "$HOME/local-ai/ai.sh" ] && "$HOME/local-ai/ai.sh" stop >/dev/null 2>&1
         echo "Локальный ИИ выключен: модели выгружены из памяти, работают только Claude и Codex." ;;
    *)   echo "LOCAL_AI=$LOCAL_AI"; ollama ps 2>/dev/null ;;
  esac
}

cmd_reorg() {
  local r="$HOME/az-runner"
  [ -x "$r/az-agent-runner.sh" ] || { echo "runner не установлен в $r"; return 1; }
  if [ "${1:-}" = status ]; then "$r/az-agent-runner.sh" --status; echo; tail -n 15 "$r/logs/runner.log" 2>/dev/null; return; fi
  exec "$r/start.sh"
}

# ---------- разбор аргументов ----------
sub="${1:-help}"; shift || true
FULL=0; DIR="$HOME"; PROMPT=""; PROBE=0; POS=()
while [ $# -gt 0 ]; do
  case $1 in
    --full) FULL=1 ;; --safe) FULL=0 ;;
    --dir) DIR=$2; shift ;; --prompt) PROMPT=$2; shift ;;
    --probe) PROBE=1 ;;
    *) POS+=("$1") ;;
  esac; shift
done
DIR="${DIR/#\~/$HOME}"
[ -d "$DIR" ] || { echo "Папка не найдена: $DIR"; exit 1; }

case $sub in
  auto)   cmd_auto "$FULL" "$DIR" "$PROMPT" ;;
  run)    a="${POS[0]:-claude}"; agent_enabled "$a" || { echo "Локальный ИИ выключен: az-agents local on"; exit 1; }
          build_cmd "$a" "$FULL" "$PROMPT" && cd "$DIR" && exec "${CMD[@]}" ;;
  limits) cmd_limits "$PROBE" ;;
  local)  cmd_local "${POS[0]:-status}" ;;
  reorg)  cmd_reorg "${POS[0]:-}" ;;
  config) cat "$CONF" ;;
  *)      sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
