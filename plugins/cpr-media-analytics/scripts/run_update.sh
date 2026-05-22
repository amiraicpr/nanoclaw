#!/bin/bash
# Cron скрипт для CPR Media Analytics — обновление базы каждые 4 часа
# crontab: 13 */4 * * * /Users/milagpt/cpr-media-analytics/scripts/run_update.sh

set -e

PROJECT_DIR="/Users/milagpt/cpr-media-analytics"
VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"
LOG_FILE="$PROJECT_DIR/data/update.log"

cd "$PROJECT_DIR"
mkdir -p data

{
    echo ""
    echo "=================================================="
    echo "RUN: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "=================================================="
    "$VENV_PYTHON" run.py update
} >> "$LOG_FILE" 2>&1
