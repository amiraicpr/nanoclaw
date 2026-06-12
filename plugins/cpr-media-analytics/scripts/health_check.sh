#!/bin/bash
# CPR pipeline health check. Runs every 30 min via launchd com.cpr.healthcheck.
# Logs status to data/health.log. Exits 1 if any check fails (launchd will note in
# its own logs; doesn't push notifications anywhere by default).

set -u

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB="$PROJECT_DIR/data/cpr_analytics.db"
LOG="$PROJECT_DIR/data/health.log"
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)
STATUS=0
ISSUES=()

# 1. nanoclaw service alive
if ! launchctl list com.nanoclaw >/dev/null 2>&1; then
  ISSUES+=("nanoclaw service is not registered with launchd")
  STATUS=1
fi

# 2. cron com.cpr.update is registered
if ! launchctl list com.cpr.update >/dev/null 2>&1; then
  ISSUES+=("com.cpr.update is not loaded — cron won't fire")
  STATUS=1
fi

# 3. Latest post in DB collected within last 8h (cron is 4h, so 8h means TWO consecutive misses)
if [ -f "$DB" ]; then
  LATEST=$(sqlite3 "$DB" "SELECT MAX(collected_at) FROM posts" 2>/dev/null)
  if [ -n "$LATEST" ]; then
    LATEST_EPOCH=$(date -j -f "%Y-%m-%dT%H:%M:%S" "${LATEST:0:19}" +%s 2>/dev/null || echo 0)
    NOW_EPOCH=$(date +%s)
    AGE_HOURS=$(( (NOW_EPOCH - LATEST_EPOCH) / 3600 ))
    if [ "$AGE_HOURS" -gt 8 ]; then
      ISSUES+=("latest post is ${AGE_HOURS}h old (threshold 8h) — collection may be broken")
      STATUS=1
    fi
  else
    ISSUES+=("DB returned no MAX(collected_at) — possible corruption or empty table")
    STATUS=1
  fi

  # 4. Latest Telegram-source post within last 12h (some channels rarely post, but 12h gap usually means session/auth)
  TG_LATEST=$(sqlite3 "$DB" "SELECT MAX(collected_at) FROM posts WHERE source_type='telegram'" 2>/dev/null)
  if [ -n "$TG_LATEST" ]; then
    TG_EPOCH=$(date -j -f "%Y-%m-%dT%H:%M:%S" "${TG_LATEST:0:19}" +%s 2>/dev/null || echo 0)
    TG_AGE_HOURS=$(( (NOW_EPOCH - TG_EPOCH) / 3600 ))
    if [ "$TG_AGE_HOURS" -gt 12 ]; then
      ISSUES+=("latest Telegram-source post is ${TG_AGE_HOURS}h old — Telethon session may be broken")
      STATUS=1
    fi
  fi
else
  ISSUES+=("DB file missing at $DB")
  STATUS=1
fi

# 5. Analyzer lag — posts collected >8h ago but still unanalyzed.
# Catches the failure mode where the cron is running (collection fresh) but
# the analyzer is dead (API credit, OneCLI key, etc). If we don't watch
# this, "Aziz Reporter" silently reports "no hokimiyat news" for days while
# the backlog grows.
ANALYZE_BACKLOG_THRESHOLD=200
if [ -f "$DB" ]; then
  BACKLOG=$(sqlite3 "$DB" "
    SELECT COUNT(*) FROM posts
    WHERE collected_at < datetime('now', '-8 hours')
      AND analyzed_at IS NULL
  " 2>/dev/null)
  if [ -n "$BACKLOG" ] && [ "$BACKLOG" -gt "$ANALYZE_BACKLOG_THRESHOLD" ]; then
    ISSUES+=("analyzer backlog ${BACKLOG} posts >8h old still unanalyzed (threshold ${ANALYZE_BACKLOG_THRESHOLD}) — analysis pipeline may be broken")
    STATUS=1
  fi
fi

# 6. Free disk space in project dir (need >1GB)
FREE_KB=$(df -k "$PROJECT_DIR" | tail -1 | awk '{print $4}')
FREE_GB=$(( FREE_KB / 1024 / 1024 ))
if [ "$FREE_GB" -lt 1 ]; then
  ISSUES+=("only ${FREE_GB}GB free disk in project mount — risk of cron failures")
  STATUS=1
fi

# Append to log
{
  if [ "$STATUS" -eq 0 ]; then
    echo "$NOW OK  latest_post_age=${AGE_HOURS:-?}h tg_age=${TG_AGE_HOURS:-?}h backlog=${BACKLOG:-?} free=${FREE_GB}GB"
  else
    echo "$NOW FAIL ${ISSUES[*]}"
  fi
} >> "$LOG"

exit "$STATUS"
