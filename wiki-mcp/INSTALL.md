# wiki-mcp installation guide

For nanoclaw clones (Сафи, Милена, Амир AI, …) bringing up their own wiki-mcp.

## Prerequisites

- macOS or Linux host
- `bun` installed (https://bun.sh) and in PATH
- `git` in PATH
- Your nanoclaw install at `<INSTALL_ROOT>` (folder name `<clone>-nanoclaw`)

## 1. Get the code

If you cloned `shakhruz/milagpt_nanoclaw` — you already have `wiki-mcp/` inside the repo.

If you started from a sibling install (e.g. you already had `mila-nanoclaw/` and you're cloning into `safi-nanoclaw/`):

```bash
cp -r /path/to/mila-nanoclaw/wiki-mcp/ /path/to/safi-nanoclaw/wiki-mcp/
```

Or pull from the wiki skills bundle:

```bash
tar xzf wiki-mcp-skill.tar.gz -C <INSTALL_ROOT>/
```

## 2. Run the installer

```bash
cd <INSTALL_ROOT>/wiki-mcp
bash install.sh
```

What it does (in order):

1. Validates `bun` + `git` exist.
2. Picks an `INSTALL_SLUG` (defaults to the folder name minus `-nanoclaw`).
3. Picks a free `PORT` (default 10256; auto-increments if busy — important for multi-clone hosts).
4. Generates a fresh `WIKI_MCP_TOKEN` (or reuses one from an existing plist).
5. Defaults `WIKI_ROOT` to `<INSTALL_ROOT>/groups/telegram_main/wiki/` — override with env.
6. Renders both plists from `templates/` substituting your values.
7. Installs into `~/Library/LaunchAgents/`.
8. Loads `com.nanoclaw.<slug>.wiki-mcp` immediately.
9. Prints the `container.json` snippet you need to paste into each agent_group.

Non-interactive example:

```bash
INSTALL_SLUG=safi \
WIKI_ROOT=/Users/safigpt/safi-nanoclaw/groups/main/wiki \
PORT=10260 \
bash install.sh
```

## 3. Wire each agent_group

Open every `groups/<g>/container.json` that should have wiki access and merge into `mcpServers`:

```jsonc
{
  "mcpServers": {
    // ... your existing servers ...
    "wiki": {
      "type": "http",
      "url": "http://192.168.64.1:10256",
      "headers": {
        "X-Agent-Id": "telegram_main",
        "Authorization": "Bearer <YOUR_TOKEN>"
      }
    }
  }
}
```

- `url`: substitute the actual PORT you picked. `192.168.64.1` is the Apple Container bridge gateway — from inside the container that's how to reach `127.0.0.1` of the host. For Docker installs use `host.docker.internal:<PORT>`.
- `X-Agent-Id`: **must match the folder name of this agent_group**. It feeds the audit log and git commit author so you can tell who wrote what.
- `Authorization`: the token from `install.sh` output. Or grep `~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-mcp.plist` for `WIKI_MCP_TOKEN`.

After editing, restart the affected containers so they pick up the new MCP config:

```bash
launchctl kickstart -k gui/$(id -u)/com.nanoclaw   # macOS nanoclaw host
# or kill the specific container; host will respawn on next message
```

## 4. (Optional) Enable off-site git sync

`sync-wiki.sh` (also installed as `com.nanoclaw.<slug>.wiki-sync`) pushes every 15 min to a remote. Useful as backup if the host disk dies.

```bash
cd <WIKI_ROOT>
git remote add origin git@github.com:<you>/<your-wiki-repo>.git   # private repo recommended
git push -u origin main

# Then load the sync service:
launchctl load ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-sync.plist
```

⚠️ **Two clones must NOT share the same git remote** — they will conflict every 15 min and one will lose. Use separate repos or separate branches with rebase-only push for each clone.

## 5. Verify

```bash
# Server logs
tail -f <INSTALL_ROOT>/wiki-mcp/wiki-mcp.log

# Audit log (live calls)
sqlite3 <WIKI_ROOT>/.audit/audit.db 'SELECT timestamp, client_id, tool, status FROM audit ORDER BY id DESC LIMIT 20'

# Smoke test from host (with token)
curl -sS http://127.0.0.1:<PORT>/ \
  -H "Authorization: Bearer <TOKEN>" \
  -H "X-Agent-Id: smoke-test" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

You should see all 7 tools in the response.

## Uninstall

```bash
launchctl unload ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-mcp.plist
launchctl unload ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-sync.plist
rm ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-{mcp,sync}.plist
```

`WIKI_ROOT` contents are not touched — your wiki survives uninstall.

## Linux / systemd

The plist templates are macOS-only. For Linux, write a systemd `--user` unit:

```ini
# ~/.config/systemd/user/nanoclaw-<slug>-wiki-mcp.service
[Unit]
Description=Wiki MCP for nanoclaw <slug>
After=network.target

[Service]
ExecStart=/path/to/bun run /path/to/<INSTALL_ROOT>/wiki-mcp/src/index.ts
WorkingDirectory=/path/to/<INSTALL_ROOT>/wiki-mcp
Environment=WIKI_ROOT=/path/to/wiki
Environment=PORT=10256
Environment=HOST=127.0.0.1
Environment=WIKI_MCP_TOKEN=<token>
Restart=always

[Install]
WantedBy=default.target
```

Then `systemctl --user daemon-reload && systemctl --user enable --now nanoclaw-<slug>-wiki-mcp`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `WIKI_ROOT env not set. Refusing to start.` | Old plist had hardcoded default; new code refuses. Set `WIKI_ROOT` in plist EnvironmentVariables. |
| Agent gets `Unauthorized` | Token mismatch between `container.json` and the plist. Grep both, align. |
| Agent doesn't see `mcp__wiki__*` tools | Container hasn't restarted since you edited `container.json`. Kickstart nanoclaw host. |
| `git push` fails in wiki-sync | Remote not configured, or auth failure. Run `git push` manually in `WIKI_ROOT` to debug. |
| `Path escape attempted: ../etc/passwd` | Traversal blocked by `safePath()`. Use relative paths only. |
| Two agents lose each other's writes on same file | Concurrency — no file locks. Move the workflow to single-writer or use a DB. |
