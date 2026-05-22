# 02 — Architecture

## Why userbot, not Bot API?

The Telegram Bot API is a thin REST wrapper over MTProto with a long
list of intentional restrictions. Many things the platform allows in
its native MTProto protocol are simply not exposed to bots — and
sometimes the Bot API silently drops events instead of erroring.

This is the list of pain points the userbot fixes:

| Need | Bot API status | Userbot |
|------|----------------|---------|
| Voice messages in forum-mode supergroups | **Silently dropped.** Even with `can_read_all_group_messages: true`, the bot never sees them. | Received via Telethon `NewMessage` |
| Read message history (more than the last batch of updates) | No endpoint exists. `getUpdates` only returns un-acked events. | `client.iter_messages(chat, limit=N)` walks back as far as you like |
| Search across chats by keyword | No endpoint. | `client.iter_messages(..., search=q)` and MTProto-side search |
| Read DMs to other people / channels you don't own | Restricted — bots see only mentions / replies and the chats they were explicitly added to. | Reads anything the userbot's account can see |
| Download media > 20 MB | Hard cap on `getFile`. | MTProto has no equivalent cap (Telegram clients regularly handle 2 GB files) |
| Set a supergroup / channel photo | Possible only via the `editPhoto` Bot API method, which requires the bot to be admin with `can_change_info`. Works, but Bot's profile photo can't be set by the bot itself. | `EditPhotoRequest`, and also `UploadProfilePhotoRequest` for bots you own |
| Publish a Story | No Bot API at all. | `SendStoryRequest` (requires Premium for user stories) |
| Native scheduled posts on Telegram's server-side queue | Bot API has `sendMessage(schedule_date=…)` but no listing / editing / cancelling. | Full CRUD via MTProto |
| Forward with "drop author" (hide forwarded-from header) | Not exposed. | `client.forward_messages(drop_author=True)` |
| Discover forum topic ids | No clean endpoint; you have to receive a topic message first. | `GetForumTopicsRequest` lists them all |

## Two components

```
+-------------------------+      +-------------------------+
|   server.py             |      |   voice_bridge.py       |
|   (FastMCP)             |      |   (Telethon handlers)   |
|                         |      |                         |
|   - tool registry       |      |   - _handle_voice       |
|   - HTTP /mcp on :3002  |      |   - _handle_document    |
|   - stdio + SSE         |      |   - tenant routing      |
|     transports          |      |   - Deepgram POST       |
+-----------+-------------+      +-----------+-------------+
            |                                |
            |                                |
            v                                v
        +------------------------------------------+
        |       single Telethon client             |
        |       (one .session file per host)       |
        +------------------------------------------+
                              |
                              v MTProto
                          Telegram cloud
```

`server.py:_http_main_with_voice_bridge` wires both into the same
asyncio loop. They share one `TelegramClient` so there is exactly one
session file and one MTProto connection.

## MCP integration

`server.py` uses `mcp.server.fastmcp.FastMCP` and supports three
transports:

- **`http`** (recommended for production) — Streamable HTTP on
  `:3002`, the modern MCP transport. Matches the Claude Agent SDK's
  `type: 'http'` config. POST `/mcp` with a JSON-RPC body.
- **`sse`** — legacy SSE transport (GET `/sse`, POST `/messages`).
  Kept for older clients.
- **`stdio`** — when the script is launched without args. Useful for
  command-line testing and one-shot invocations.

Agent-side config (Claude Agent SDK example):

```ts
mcpServers: {
  "telegram-userbot": {
    type: "http",
    url: "http://localhost:3002/mcp",
  },
}
```

Or for stdio:

```ts
mcpServers: {
  "telegram-userbot": {
    type: "stdio",
    command: "/path/to/.venv/bin/python3.12",
    args: ["/path/to/server.py"],
  },
}
```

## Voice + document bridge flow

This is the part that fixes the forum-voice gap. Imagine a user posts
a voice message in supergroup `-1003766101438` topic id `142`:

1. Telethon receives `NewMessage(chats=[union of all tenants])` and
   fires `_handle_voice(event)` in `voice_bridge.py`.
2. The bridge looks up which tenant owns `event.chat_id` via the
   `TenantRegistry` index. If none, drop.
3. Dedup check on `(chat_id, msg_id)` — 60 s TTL — in case Bot API
   simultaneously delivered the same message.
4. `await msg.download_media(file=/tmp/voice-bridge-...)`.
5. POST the raw audio to Deepgram nova-2 RU and get a transcript.
6. Extract the forum topic via `_extract_thread_id(msg)` — tries
   `reply_to.reply_to_top_id`, then `reply_to.forum_topic`, then a
   `chat.forum=True` fallback (covers Telethon edge cases with
   forwarded posts).
7. Build a synthetic Bot API `Update` JSON:
   ```json
   {
     "update_id": <random>,
     "message": {
       "message_id": <msg.id + 1_000_000_000>,
       "from": {"id": <sender>, "is_bot": false, "first_name": "..."},
       "chat": {"id": <chat_id>, "type": "supergroup", "is_forum": true},
       "date": <unix ts>,
       "text": "🎙️ [12s voice via userbot]: <transcript>",
       "message_thread_id": 142,
       "is_topic_message": true
     }
   }
   ```
   Note the **`+ 1_000_000_000` offset** on `message_id` — it avoids
   colliding with real Bot-API msg_ids in downstream dedup tables
   keyed on `(chat_id, message_id)`.
8. POST to the tenant's `webhook_url` (typically
   `http://localhost:3000/webhook/telegram`).

For documents / video / audio / photo / video_notes, the flow is the
same except step 5 is replaced by "save to `cache_dir/{chat_id}-{msg_id}.{ext}`"
and the text body becomes:

```
🎬 [video via userbot, 14 MB]
Local path (read-only mount): /workspace/global/wiki/cache/document-bridge/<file>

Caption:
<original caption if any>
```

The agent container has `cache_dir` mounted as
`/workspace/global/wiki/cache/document-bridge` (read-only), so it can
just `Read` the file by the path that appears in the message.

## Tenant routing

`voice_bridge_config.py:TenantRegistry`:

- `load_all()` reads every `tenants/*.toml`.
- For each tenant with `auto_discover=true`, runs a read-only query
  against `db_path`:
  ```sql
  SELECT DISTINCT mg.platform_id
  FROM messaging_groups mg
  JOIN messaging_group_agents mga ON mga.messaging_group_id = mg.id
  WHERE mg.platform_id LIKE 'telegram:-100%' AND mg.is_group = 1
  ```
- Strips the `telegram:` prefix, parses the negative chat_id.
- Builds `{chat_id -> TenantConfig}` and tells Telethon to subscribe
  to the union via
  `events.NewMessage(chats=registry.all_chat_ids(), incoming=True)`.
- A `start_refresh_task()` coroutine re-runs the same query every 15
  minutes so newly-added supergroups appear without restart.

If you don't have NanoClaw, set `auto_discover = false` and provide an
explicit `chat_ids = [-1003..., -1003...]` list in the TOML.

## QR re-auth

`qr_reauth.py` is the helper for first-time login or after a session
file is lost / corrupted. It uses Telethon's `qr_login()` which prints
a `tg://login?token=...` URL the operator scans from the Telegram app.
The helper writes a PNG to `/tmp/nanoclaw-qr-login.png` and progress
JSON to `/tmp/nanoclaw-qr-status.json` (states: `starting`, `qr_ready`,
`scanned`, `need_2fa`, `error`).

If the account has 2FA enabled, the helper expects the cloud password
in macOS Keychain under `nanoclaw-telegram-2fa-password`. On Linux
edit the `kc_get()` call to read from a file or env var.

The new session lands at `data/telegram-new.session` so it doesn't
disturb a running scanner — the operator can verify the scan, then
manually `mv` it over `data/telegram.session` and `launchctl
kickstart` the scanner.

## Path translation

`server.py:_resolve_host_path()` translates container-mount paths to
host paths so agents can pass `/workspace/global/...` (their view) and
the scanner reads them off the host filesystem:

```
/workspace/global/...    →  <NANOCLAW_REPO>/groups/global/...
/workspace/group/...     →  <NANOCLAW_REPO>/groups/<NANOCLAW_GROUP_FOLDER>/...
anything else            →  passthrough
```

The env vars `NANOCLAW_REPO` (the host path to the install) and
`NANOCLAW_GROUP_FOLDER` (default `telegram_main`) configure the
translation. Adjust them in the launchd / systemd unit, or pass
`image_base64` instead and skip path translation entirely.
