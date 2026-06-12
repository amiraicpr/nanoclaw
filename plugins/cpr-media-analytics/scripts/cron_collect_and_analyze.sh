#!/bin/bash
# Cron wrapper: collect, then analyze. Called by launchd com.cpr.update.
#
# Collection: gathers RSS + web + Telegram + (Apify-paid) sources into
# `posts` with analyzed_at=NULL. Always runs.
#
# Analysis: drains everything currently marked unanalyzed via Claude Code
# subscription (`claude -p` backend — see src/analysis/claude_cli_client.py).
# No ANTHROPIC_API_KEY required. Bounded by ANALYSIS_MAX_PER_RUN so a
# single cron tick can't burn an entire 5-hour subscription window.
set -u

PROJECT_DIR="/Users/amirai/cpr-media-analytics"
PY="$PROJECT_DIR/.venv/bin/python"

# `claude -p` must be resolvable. Cmux ships it under /Applications/.
export PATH="/Applications/cmux.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

# Default backend — uses Mac Studio's Claude Code subscription via claude -p.
# Switch to anthropic_api to use an ANTHROPIC_API_KEY directly (if ever added).
export ANALYSIS_BACKEND="${ANALYSIS_BACKEND:-claude_cli}"
export ANALYSIS_CONCURRENCY="${ANALYSIS_CONCURRENCY:-4}"

cd "$PROJECT_DIR"

# Step 1 — always collect.
"$PY" run.py collect

# Step 2 — analyze the queue. Skip if claude binary is missing (analysis
# would just fail every post anyway; better to leave the queue and let
# the next cron tick try again after binary is repaired).
if command -v claude >/dev/null 2>&1; then
  "$PY" run.py analyze
else
  echo "[cron] claude binary not in PATH — skipping analyze step"
fi
