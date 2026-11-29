#!/usr/bin/env bash
# Создаёт рабочую папку и очередь задач для этапов реорганизации GitHub.
# Использование: ./az-seed-tasks.sh /путь/к/MASTER-REORGANIZATION-v3.md
set -euo pipefail
MASTER="${1:?укажи путь к MASTER-REORGANIZATION-v3.md}"
RUNNER_HOME="${RUNNER_HOME:-$HOME/az-runner}"
DRAFT="${DRAFT:-$HOME/az-workspace-draft}"
mkdir -p "$DRAFT/reports" "$HOME/work" "$RUNNER_HOME"/{pending,done,failed}
if [ ! -e "$DRAFT/MASTER-REORGANIZATION-v3.md" ]; then cp "$MASTER" "$DRAFT/MASTER-REORGANIZATION-v3.md"; fi
if [ ! -d "$DRAFT/.git" ]; then
  git -C "$DRAFT" init -q
  git -C "$DRAFT" config user.name "${GIT_NAME:-a-zcare}"
  git -C "$DRAFT" config user.email "${GIT_EMAIL:-noreply@users.noreply.github.com}"
  printf '%s\n' '.az/' > "$DRAFT/.gitignore"
  git -C "$DRAFT" add . && git -C "$DRAFT" commit -qm "init az-workspace-draft"
fi

STOP_AFTER="${STOP_AFTER:-99}"   # например STOP_AFTER=2: создать только этапы 0-2 (контрольная точка)
mk() {  # $1=номер $2=имя $3=файл-результата $4=текст
  [ "$((10#$1))" -gt "$STOP_AFTER" ] && return 0
  local f="$RUNNER_HOME/pending/$1-$2.md"
  if [ -e "$f" ] || [ -e "$RUNNER_HOME/done/$1-$2.md" ] || [ -e "$RUNNER_HOME/failed/$1-$2.md" ]; then echo "пропуск $1-$2 (уже есть)"; return 0; fi
  local dependencies=(
    '' '00-stage0-backups' '01-stage1-audit' '02-stage2-arch'
    '03-stage3-security' '04-stage4-migrate' '05-stage5-demo'
  )
  cat > "$f" <<TASK
REPO=$DRAFT
AGENT=auto
REQUIRES=${dependencies[$((10#$1))]}
OUTPUT=$3

Рабочая папка: $DRAFT (там MASTER-REORGANIZATION-v3.md, STATE.md, reports/). Клоны репозиториев держи в $HOME/work.
Прочитай разделы 0–3 и 10 из MASTER-REORGANIZATION-v3.md и STATE.md, если он есть. Если предыдущий этап не завершён (нет его reports/stage-*-report.md), остановись и запиши причину в DECISIONS.md.
$4
Когда этап завершён, создай файл $3 (сводка по разделу 7) и обнови STATE.md. Не создавай файл результата, пока этап не выполнен и не проверен.
TASK
}
mk 00 stage0-backups   reports/stage-0-report.md "Выполни Этап 0 (резервные копии, проверка восстановления, контрольные суммы). Копии храни вне публичных репозиториев."
mk 01 stage1-audit     reports/stage-1-report.md "Выполни Этап 1 (аудит, только чтение, секреты по всей истории). Результаты по проектам: reports/audit-<проект>.md."
mk 02 stage2-arch      reports/stage-2-report.md "Выполни Этап 2 (архитектура и карта миграции). Не жди подтверждения, решения по разделу 3, спорное в DECISIONS.md."
mk 03 stage3-security  reports/stage-3-report.md "Выполни Этап 3 (безопасность). Секреты в отчётах маскируй. Действия раздела 1Б только подготовь."
mk 04 stage4-migrate   reports/stage-4-report.md "Выполни Этап 4 (перенос по одному проекту в порядке раздела 4, ветка, PR, тесты до и после) вместе с разделом 9 (az-agent-kit). Слияние в main по разделу 10."
mk 05 stage5-demo      reports/stage-5-report.md "Выполни Этап 5 (демо, только подготовка сборок, публикация по разделу 1Б)."
mk 06 stage6-final     reports/FINAL.md          "Выполни Этап 6 и раздел 10: повторные проверки, чистые клоны main, итоговая таблица FINAL.md."
echo "Очередь:"; ls "$RUNNER_HOME/pending"
