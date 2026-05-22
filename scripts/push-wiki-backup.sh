#!/bin/bash
# Auto-commit + push for the wiki backup repo.
#
# The wiki at ~/nanoclaw/groups/dm-with-amirai/wiki/ is the canonical
# knowledge base. Amir AI edits it through the day; this script captures
# those edits into git and pushes to shakhruz/amirai_wiki so we have an
# off-host backup.
#
# Run by launchd com.amirai.wiki-backup once a day. Idempotent — exits
# silently when there's nothing to commit.
set -euo pipefail

WIKI_DIR="$HOME/nanoclaw/groups/dm-with-amirai/wiki"
cd "$WIKI_DIR"

# Nothing changed → no commit, no push.
if git diff --quiet && git diff --cached --quiet && [ -z "$(git status --porcelain)" ]; then
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') wiki: clean, nothing to push"
  exit 0
fi

git add -A
git -c user.email=amiraicpr@icloud.com \
    -c user.name="Amir AI (auto-backup)" \
    commit -m "auto: wiki snapshot $(date '+%Y-%m-%d %H:%M %Z')"
git push origin main
echo "$(date '+%Y-%m-%dT%H:%M:%S%z') wiki: snapshot pushed"
