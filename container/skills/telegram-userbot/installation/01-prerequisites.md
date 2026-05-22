# 01 — Prerequisites

This document lists what you need on the host before installing the
userbot bundle.

## Host operating system

- **macOS 13+** (tested on Apple Silicon and Intel) — uses launchd.
- **Linux** (any modern distro with systemd) — uses a `.service` unit.

Anything that can run Python 3.12 and an HTTP listener will work; the
launchd / systemd unit is just for persistence.

## Python

- **Python 3.12** specifically. `voice_bridge_config.py` uses
  `tomllib` (stdlib only on 3.11+), and the rest of the code is tested
  on 3.12. On macOS, install via `brew install python@3.12`.

```bash
python3.12 --version  # should print 3.12.x
```

You will create a venv inside the project dir — no need to install
anything globally.

## Telegram account

- An account dedicated to userbot use is strongly recommended. Don't
  use your personal account if you can avoid it — abuse of the API
  can result in account bans, and the session file effectively *is*
  your account.
- The account needs to be **already a member** of every channel and
  supergroup it should read from. Userbots can't read chats they
  haven't joined.
- `api_id` + `api_hash` — get these from
  <https://my.telegram.org/apps>. One pair per account is plenty.
- (Optional) Cloud-password (2FA) — if your account has it set, the
  QR re-auth helper will prompt for it; store it in the macOS Keychain
  under `nanoclaw-telegram-2fa-password` (or pass via env).

## Deepgram (optional but recommended)

The voice bridge transcribes voice messages via Deepgram's nova-2 RU
model. Without a key, voice messages still relay (with a
`transcription unavailable` marker) — the agent will get the audio
file path but no transcript.

- Sign up at <https://deepgram.com> and get an API key.
- Store as `DEEPGRAM_API_KEY` in the tenant's `.env`, or in macOS
  Keychain as `nanoclaw-deepgram-api-key` (shared across tenants).

## NanoClaw / webhook receiver

The voice + document bridge is most useful with a NanoClaw-style
install on the same host. Specifically:

- The install must expose a Telegram-style webhook on a local port,
  e.g. `http://localhost:3000/webhook/telegram`, that accepts a
  standard Bot API `Update` JSON body.
- The install's central SQLite (`data/v2.db` in NanoClaw v2) should
  expose a `messaging_groups` table with `platform_id LIKE
  'telegram:-100%'` rows. The bridge auto-discovers supergroups from
  this — if your schema differs, edit `voice_bridge_config.py` or set
  `auto_discover = false` and list explicit `chat_ids`.

If you're not using NanoClaw, you can still:

- Run `server.py` standalone — all MCP tools work without the bridge.
- Use `auto_discover = false` in your tenant config and point
  `webhook_url` at any HTTP endpoint that accepts a Bot API `Update`
  payload.

## Network ports

| Port | Purpose | Direction |
|------|---------|-----------|
| 443 (outbound) | MTProto to `*.telegram.org` | host → Telegram |
| 3002 (local) | MCP HTTP, default in `server.py` | agent → scanner |
| 3000 (local) | NanoClaw webhook (configurable per tenant) | scanner → webhook |

If you run multiple NanoClaw installs on the same host, give each one a
distinct webhook port; the tenant TOML decides which port the bridge
POSTs to.

## Disk

Negligible for the service itself (~10 MB venv + ~1 MB code).

The **document cache** can grow: every voice / video / document /
photo posted in a subscribed supergroup gets cached to the tenant's
`cache_dir` so the agent can read the file by container-mount path.
Size depends on traffic — Mila's install runs ~500 MB / week with
moderate use. Consider a weekly cron to prune `cache_dir` files older
than N days if you have heavy attachment traffic. The bridge caps
individual files at **500 MB** (`voice_bridge.py:350`).

## What you don't need

- No Docker, no container runtime. The scanner runs natively on the
  host. (Agent containers consume it over HTTP.)
- No Redis, no Postgres, no message broker. State lives in the
  Telethon session file (SQLite) and the per-tenant TOML files.
- No `nginx`, no TLS termination. The MCP server speaks plain HTTP on
  localhost only.
