#!/usr/bin/env bash
set -euo pipefail
root="${RUNNER_HOME:-$HOME/az-runner}"
session="${AZ_TMUX_SESSION:-az}"
if [[ "${1:-}" == --stop ]]; then
  if ! tmux has-session -t "=$session" 2>/dev/null; then exit 0; fi
  exec tmux send-keys -t "=$session:0.0" C-c
fi
detach=0
if [[ "${1:-}" == --detach ]]; then detach=1; shift; fi
# Режим полных прав запоминается: запуск с --full создаёт state/full-rights, --safe его снимает.
# Тогда кнопки AZ AI Center и повторные запуски без флага не возвращают runner в безопасный режим.
mkdir -p "$root/state"
case " $* " in
  *" --full "*) touch "$root/state/full-rights" ;;
  *" --safe "*) rm -f "$root/state/full-rights"; set -- "${@/--safe/}" ;;
  *) [[ -f "$root/state/full-rights" ]] && set -- "$@" --full ;;
esac
printf -v cmd '%q ' env "RUNNER_HOME=$root" "$root/.run-inner.sh" "$@"
if ! tmux has-session -t "=$session" 2>/dev/null; then
  tmux new-session -d -s "$session" "$cmd" || tmux has-session -t "=$session"
fi
[[ "$detach" == 1 ]] && exit 0
if [[ -n "${TMUX:-}" ]]; then exec tmux switch-client -t "=$session"; fi
exec tmux attach-session -t "=$session"
