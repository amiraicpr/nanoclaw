#!/usr/bin/env bash
# sync-wiki.sh — push wiki to remote git repo (off-site backup).
#
# Run via launchd com.nanoclaw.<install>.wiki-sync every 15 minutes.
# Idempotent: if no new commits — git push is a no-op.
# If remote unreachable — exit 1, doesn't block next run.
#
# Required env:
#   WIKI_ROOT      absolute path to wiki dir (must be a git repo)
#
# Optional env:
#   WIKI_REMOTE    remote name (default: origin)
#   WIKI_BRANCH    branch (default: main)

set -e

if [ -z "$WIKI_ROOT" ]; then
  echo "err: WIKI_ROOT env not set" >&2
  exit 1
fi

WIKI_REMOTE="${WIKI_REMOTE:-origin}"
WIKI_BRANCH="${WIKI_BRANCH:-main}"

cd "$WIKI_ROOT"

[ -d .git ] || { echo "err: not a git repo: $WIKI_ROOT" >&2; exit 1; }

# Auto-commit any pending changes (defensive — usually wiki_write commits already)
if ! git diff --quiet HEAD; then
  git add -A
  git commit -m "auto: sync-wiki pending changes $(date -u +%Y-%m-%dT%H:%M:%SZ)" --quiet 2>/dev/null || true
fi

# Pull rebase first to avoid push conflicts (we expect to be the only writer, but be safe)
git fetch "$WIKI_REMOTE" --quiet 2>/dev/null || true
git rebase "$WIKI_REMOTE/$WIKI_BRANCH" --quiet 2>/dev/null || git rebase --abort 2>/dev/null || true

if git push "$WIKI_REMOTE" "HEAD:$WIKI_BRANCH" 2>&1; then
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] wiki-sync OK"
else
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] wiki-sync FAILED" >&2
  exit 1
fi
