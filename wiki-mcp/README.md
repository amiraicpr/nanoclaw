# wiki-mcp — second-brain MCP server for nanoclaw

A standalone MCP server that exposes a directory of Markdown files as 7 tools (`wiki_read`, `wiki_write`, `wiki_list`, `wiki_search`, `wiki_delete`, `wiki_history`, `wiki_append_idea`) over HTTP. Every nanoclaw agent that mounts it gets a shared writable "second brain" with full-text search, git history, soft-delete, and per-agent audit logs.

Designed as a **per-clone install**: every nanoclaw install (Mila, Сафи, Милена, Амир AI, …) runs its own wiki-mcp process, on its own port, against its own `WIKI_ROOT`, with its own bearer token and (optionally) its own git remote. No data crosses between clones unless the operator explicitly sets up a shared remote.

## When this is useful

- Many agents in one nanoclaw need to read/write the same knowledge base (clients, decisions, journal, transcripts).
- You want every write to land in `git log` automatically — full audit trail, easy rollback.
- You want full-text search (FTS5 BM25) across all `.md` files without reindexing or extra infra.
- You want one storage layer that's also reachable from external MCP clients (Claude Desktop, nanobot, custom apps).
- You want the same plugin shape to work across Mila, Сафи, Милена — clone the install, run `install.sh`, paste the snippet, done.

## When NOT to use this

- **Single-agent installs** that already write to local `.md` files just fine. The overhead (separate process, HTTP, bearer token) isn't worth it for one agent.
- **High-frequency concurrent writes to the same file.** There are no file-level locks. If two agents `wiki_write` the same path within milliseconds, the loser silently overwrites. For shared counters / atomic operations — use a DB, not this.
- **Large binary content.** Markdown only. FTS5 index will balloon and `git diff` becomes useless. Keep videos, images, audio elsewhere (e.g. host-side `cache/` outside `WIKI_ROOT`).
- **Sensitive secrets.** Anything you `wiki_write` enters `git history` forever. Token rotation doesn't help — old commits keep the value. If you must store credentials, use OneCLI vault.
- **Cross-clone shared knowledge.** Each install has its own WIKI_ROOT. Two clones writing to the same disk path will git-conflict every 15 minutes. If you want shared knowledge — set up read-only mirroring via a separate git remote, don't share `WIKI_ROOT`.

## Architecture

```
            ┌──────────────────────────────────────────┐
            │  nanoclaw agent containers (per-group)   │
            │  container.json → mcpServers.wiki        │
            │  type: http, url: 192.168.64.1:<PORT>    │
            └──────────────────┬───────────────────────┘
                               │  HTTP + Bearer token
                               │  X-Agent-Id: <folder>
                               ▼
            ┌──────────────────────────────────────────┐
            │  wiki-mcp HTTP server (Bun, port 10256+) │
            │  • MCP transport (streamable HTTP)       │
            │  • Server class with tool handlers       │
            └──────────────────┬───────────────────────┘
                               │
                               ▼
            ┌──────────────────────────────────────────┐
            │  $WIKI_ROOT  (one dir, plain markdown)   │
            │  ├── journal/, projects/, sources/, …    │
            │  ├── .git/      (auto-init on first run) │
            │  ├── .audit/    (SQLite — every call)    │
            │  ├── .fts/      (SQLite FTS5 index)      │
            │  └── .trash/    (soft-deleted files)     │
            └──────────────────────────────────────────┘
                               │  (optional)
                               ▼
                  sync-wiki.sh → git push → GitHub
                  (launchd every 15 min)
```

## Install

```bash
cd <your-nanoclaw-install>/wiki-mcp
bash install.sh
```

The installer:

1. Picks a free PORT (default 10256, increments if taken).
2. Generates a fresh `WIKI_MCP_TOKEN` (or reuses one from an existing plist).
3. Defaults `WIKI_ROOT` to `$INSTALL_ROOT/groups/telegram_main/wiki/` (override with `WIKI_ROOT=… bash install.sh`).
4. Renders `com.nanoclaw.<install-slug>.wiki-mcp.plist` from `templates/`.
5. Loads it via `launchctl`.
6. Prints the `container.json` snippet you need to paste into each agent_group that should have wiki access.

To enable off-site backup (git push every 15 min), set up a private git remote in `$WIKI_ROOT` and load `com.nanoclaw.<install-slug>.wiki-sync.plist`.

## Configuration

| Env | Required | Default | Notes |
|---|---|---|---|
| `WIKI_ROOT` | yes | (none — server refuses to start) | Absolute path to wiki directory. Auto-created if missing. |
| `PORT` | no | `10256` | HTTP listen port. Each clone should use a different port. |
| `HOST` | no | `127.0.0.1` | Listen address. For Apple Container reach-host = `192.168.64.1`. |
| `WIKI_MCP_TOKEN` | recommended | (none = open access) | Bearer token. Required header: `Authorization: Bearer <token>`. |

Client identification:

| Header | Purpose |
|---|---|
| `X-Agent-Id` | Audit log `client_id` column + git commit author. Set per-agent in `container.json`. |
| `X-Client-Name` | Fallback if `X-Agent-Id` missing. |

## Security model

Three layers:

1. **Network** — bind to loopback or container-bridge IP only. Don't expose to LAN/Internet unless you put it behind a real reverse proxy.
2. **Bearer token** — set `WIKI_MCP_TOKEN`. Generated per-install by `install.sh`. Rotate by regenerating + updating each `container.json`.
3. **Audit** — every call (success or error) lands in `$WIKI_ROOT/.audit/audit.db` with `client_id`, `tool`, `args` (first 500 chars), `status`, `duration_ms`. Query with `sqlite3`.

**Path traversal** is prevented in `tools.ts:safePath()` — any `..` escape throws "Path escape attempted".

**Concurrency** is not prevented. If you need atomic updates, do them in your agent logic (read-modify-write under your own lock) or use a different store.

## Tools

| Tool | Verb | Args | Returns |
|---|---|---|---|
| `wiki_read` | GET | `path` | full file text |
| `wiki_write` | PUT | `path`, `content`, `mode=create\|overwrite\|append` | OK + bytes written, auto-git-commit, auto-FTS-index |
| `wiki_list` | LIST | `dir=''`, `recursive=false` | relative paths, dot-prefixed dirs skipped |
| `wiki_search` | SEARCH | `query`, `limit=10` | FTS5 BM25-ranked, snippets with `<mark>…</mark>` |
| `wiki_delete` | DELETE | `path` | soft-deletes to `.trash/<ISO>-<path>`, git-commits removal |
| `wiki_history` | LOG | `path=''`, `limit=10` | last N commits touching path (or whole wiki) |
| `wiki_append_idea` | APPEND | `vault=content\|dev`, `title`, `source`, `tags[]`, `summary`, `application[]`, `notes` | structured append to `idea-vault/<vault>-ideas.md` |

## Used by other skills

- `container/skills/wiki/SKILL.md` — agent-side usage guide (how containers reference these tools).

## License

Internal nanoclaw plugin. See repo root LICENSE.
