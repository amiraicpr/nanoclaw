#!/usr/bin/env bash
# Эскалация подзадачи на старшую модель, оставаясь на подписке.
# Использование: escalate.sh <model> "<самодостаточный промпт>"
# Пример: escalate.sh claude-opus-4-8 "Составь аналитическую записку ..."
set -euo pipefail
if [ "$#" -lt 2 ]; then
  echo "usage: escalate.sh <model> \"<prompt>\"" >&2
  echo "models: claude-sonnet-4-6 | claude-opus-4-8 | claude-fable-5" >&2
  exit 2
fi
model="$1"; shift
prompt="$*"
# --print: неинтерактивный вывод; модель аутентифицируется подписочными кредами контейнера
exec claude --print --model "$model" "$prompt"
