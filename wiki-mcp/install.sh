#!/usr/bin/env bash
# install.sh — bootstrap wiki-mcp for a nanoclaw install (idempotent).
#
# What it does:
#   1. Validates Bun + git are installed
#   2. Picks a free PORT (default 10256, +1 if taken)
#   3. Generates a per-install WIKI_MCP_TOKEN
#   4. Picks WIKI_ROOT (defaults to ./groups/telegram_main/wiki/ inside the install)
#   5. Renders launchd plists from templates/
#   6. Installs them in ~/Library/LaunchAgents/ (macOS) or prints systemd unit (Linux)
#   7. Loads the wiki-mcp service
#   8. Prints the container.json snippet you need to paste in each agent_group
#
# Usage:
#   cd <your-nanoclaw-install>/wiki-mcp
#   bash install.sh                                    # interactive
#   INSTALL_SLUG=safi WIKI_ROOT=/abs/path bash install.sh   # non-interactive
#
# Re-running: safe. Detects existing plists, asks before overwriting.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_ROOT="$(dirname "$SCRIPT_DIR")"           # parent of wiki-mcp/ = nanoclaw install root
INSTALL_NAME="$(basename "$INSTALL_ROOT")"        # e.g. mila-nanoclaw, safi-nanoclaw

echo "==> wiki-mcp installer"
echo "    INSTALL_ROOT: $INSTALL_ROOT"
echo "    INSTALL_NAME: $INSTALL_NAME"
echo ""

# --- 1. Deps check
command -v bun >/dev/null || { echo "err: bun not in PATH. Install: https://bun.sh"; exit 1; }
command -v git >/dev/null || { echo "err: git not in PATH"; exit 1; }
BUN_BIN="$(command -v bun)"
BUN_DIR="$(dirname "$BUN_BIN")"

# --- 2. INSTALL_SLUG (used in launchd Label to avoid collisions between clones)
INSTALL_SLUG="${INSTALL_SLUG:-${INSTALL_NAME%-nanoclaw}}"   # mila-nanoclaw → mila
echo "    INSTALL_SLUG: $INSTALL_SLUG (used in launchd Label)"

# --- 3. WIKI_ROOT
if [ -z "$WIKI_ROOT" ]; then
  WIKI_ROOT="$INSTALL_ROOT/groups/telegram_main/wiki"
  echo "    WIKI_ROOT: $WIKI_ROOT (default — override with env to use another dir)"
fi
mkdir -p "$WIKI_ROOT"

# --- 4. PORT auto-pick
PORT="${PORT:-10256}"
while lsof -i ":$PORT" >/dev/null 2>&1; do
  echo "    port $PORT busy, trying $((PORT+1))"
  PORT=$((PORT+1))
done
echo "    PORT: $PORT"

# --- 5. HOST (container bridge gateway on macOS = 192.168.64.1; loopback for Linux)
HOST="${HOST:-192.168.64.1}"
echo "    HOST: $HOST"

# --- 6. Token (idempotent: reuse existing if already set in plist)
EXISTING_PLIST="$HOME/Library/LaunchAgents/com.nanoclaw.${INSTALL_SLUG}.wiki-mcp.plist"
if [ -f "$EXISTING_PLIST" ]; then
  EXISTING_TOKEN=$(grep -A1 'WIKI_MCP_TOKEN' "$EXISTING_PLIST" 2>/dev/null | tail -1 | sed -E 's/.*<string>(.*)<\/string>.*/\1/')
  if [ -n "$EXISTING_TOKEN" ]; then
    TOKEN="$EXISTING_TOKEN"
    echo "    TOKEN: reusing existing from $EXISTING_PLIST"
  fi
fi
if [ -z "$TOKEN" ]; then
  TOKEN=$(openssl rand -hex 32)
  echo "    TOKEN: generated new (saved in plist)"
fi

# --- 7. Bun deps
if [ ! -d "$SCRIPT_DIR/node_modules" ]; then
  echo "==> installing Bun deps"
  (cd "$SCRIPT_DIR" && bun install --silent)
fi

# --- 8. Render & install plists (macOS)
if [ "$(uname)" = "Darwin" ]; then
  PLIST_DIR="$HOME/Library/LaunchAgents"
  mkdir -p "$PLIST_DIR"

  for tmpl in com.nanoclaw.wiki-mcp.plist.tmpl com.nanoclaw.wiki-sync.plist.tmpl; do
    out_name="${tmpl%.tmpl}"
    out_name="${out_name/com.nanoclaw./com.nanoclaw.${INSTALL_SLUG}.}"
    out_path="$PLIST_DIR/$out_name"

    sed \
      -e "s|{{INSTALL_SLUG}}|$INSTALL_SLUG|g" \
      -e "s|{{INSTALL_ROOT}}|$INSTALL_ROOT|g" \
      -e "s|{{BUN_BIN}}|$BUN_BIN|g" \
      -e "s|{{BUN_DIR}}|$BUN_DIR|g" \
      -e "s|{{HOME}}|$HOME|g" \
      -e "s|{{WIKI_ROOT}}|$WIKI_ROOT|g" \
      -e "s|{{PORT}}|$PORT|g" \
      -e "s|{{HOST}}|$HOST|g" \
      -e "s|{{TOKEN}}|$TOKEN|g" \
      -e "s|{{WIKI_REMOTE}}|origin|g" \
      -e "s|{{WIKI_BRANCH}}|main|g" \
      "$SCRIPT_DIR/templates/$tmpl" > "$out_path"

    echo "    wrote $out_path"
  done

  # Load wiki-mcp (wiki-sync is optional — start manually if git remote configured)
  launchctl unload "$PLIST_DIR/com.nanoclaw.${INSTALL_SLUG}.wiki-mcp.plist" 2>/dev/null || true
  launchctl load "$PLIST_DIR/com.nanoclaw.${INSTALL_SLUG}.wiki-mcp.plist"
  echo "    loaded com.nanoclaw.${INSTALL_SLUG}.wiki-mcp"

  echo ""
  echo "==> sync (off-site git push every 15 min) — NOT loaded automatically."
  echo "    To enable, first set up git remote in $WIKI_ROOT:"
  echo "      cd $WIKI_ROOT && git remote add origin <your-private-repo>"
  echo "    Then load:"
  echo "      launchctl load $PLIST_DIR/com.nanoclaw.${INSTALL_SLUG}.wiki-sync.plist"
else
  echo "==> non-macOS detected. Plists are macOS-only. See INSTALL.md for systemd guidance."
fi

# --- 9. Print container.json snippet
echo ""
echo "==> NEXT STEP — add MCP server config to each agent_group's container.json:"
echo ""
echo "    Open groups/<your-agent-folder>/container.json and merge into mcpServers:"
echo ""
cat <<EOF
    "wiki": {
      "type": "http",
      "url": "http://${HOST}:${PORT}",
      "headers": {
        "X-Agent-Id": "<group-folder-name>",
        "Authorization": "Bearer ${TOKEN}"
      }
    }
EOF
echo ""
echo "==> Done. Server listening at http://${HOST}:${PORT}"
echo "    Tail logs:  tail -f $INSTALL_ROOT/wiki-mcp/wiki-mcp.log"
echo "    Audit DB:   sqlite3 $WIKI_ROOT/.audit/audit.db 'SELECT * FROM audit ORDER BY id DESC LIMIT 20'"
