---
name: telegram-userbot
description: >
  End-to-end Telegram **userbot** capability — a Telethon (MTProto) account
  that gives an agent everything the official Bot API doesn't: forum-mode
  voice/video delivery, channel scanning, DM history, search, story
  publishing, scheduled-post moderation, multi-tenant routing. Packaged as
  a stand-alone MCP server + voice/document bridge that any NanoClaw-style
  install can drop in and run as a single host service.
trigger: telegram-userbot | userbot | telethon | mtproto | forum voice | channel scan | telegram-scanner
---

# telegram-userbot — distributable userbot capability bundle

## What this skill packages

A complete drop-in replacement for "things the Telegram Bot API silently
won't do." One Python service (`telegram-scanner` in the source repo),
running as launchd / systemd, exposes ~25 MCP tools to your agents and
relays attachments from forum supergroups into your existing webhook.

Six pieces:

1. **Telethon-based MCP server** (`server.py`, 1455 lines) — channel /
   group scanning, search, DM history, publishing, scheduling, stories,
   forum-topic discovery, chat-photo updates, user profiles, metrics.
   Talks Streamable HTTP on `:3002` (also speaks stdio + SSE).

2. **Voice + document bridge** (`voice_bridge.py`) — subscribes to
   Telethon `NewMessage` for a configured set of supergroups, downloads
   voice/video/audio/document/photo, transcribes voice via Deepgram, and
   POSTs a **synthetic Bot API `Update`** to your install's
   `/webhook/telegram`. Your existing agent path then sees a normal text
   inbound carrying the transcript or a local file path. **Commit
   `bf500ba` originated the bridge; `d09e3d4` refactored it
   per-tenant.**

3. **Multi-tenant config loader** (`voice_bridge_config.py`) — one
   Telethon session can serve N NanoClaw installs (Mila, Milena, SafiAI,
   Amir AI, …) by dropping a TOML file into `tenants/`. Auto-discovers
   each install's supergroups by reading its central DB read-only every
   15 min — no scanner restart needed when an operator adds a new
   supergroup. **Commit `c95d1fe`.**

4. **QR re-auth helper** (`qr_reauth.py`) — writes a PNG to `/tmp` and a
   status JSON the orchestrator can poll. Telethon `qr_login()` round
   trip with 2FA fallback. Memory task #56.

5. **Container-side MCP tools** that consume the userbot — `read_topic_activity`
   and `inject_topic_message` in `container/agent-runner/src/mcp-tools/supervisor.ts`.
   Memory task #64.

6. **README + tenants/<name>.toml** describing the multi-tenant setup so
   the next operator can register an install in under five minutes.
   **Commit `a0a4eee`** (docs), **`dd4d3fc`** (Mila's tenant config as
   the reference example).

## When to use this skill

Use the userbot bundle whenever the official Bot API gets in your way:

- **Forum-mode supergroups eat voice/video.** Bot API doesn't deliver
  voice messages to your bot in forum-enabled supergroups, even with
  `can_read_all_group_messages: true`. Documented Telegram restriction;
  this bridge is the only way around it.
- **You want to scan channels you don't own.** Bot API only sees chats
  where the bot is a member with `can_read_all_group_messages`, and
  doesn't expose history at all. Userbot reads any chat the account is
  in.
- **You want to search across DMs / channels.** Bot API has no search
  endpoint. Userbot search runs across the account's full message graph.
- **You want history.** Bot API has no history endpoint — only
  `getUpdates` and that only returns un-acked events. Userbot iterates
  `client.iter_messages` over arbitrary depth.
- **You want to send to a specific forum topic.** Bot API supports it
  awkwardly via `message_thread_id`; userbot does it through Telethon's
  natural `reply_to=<topic_root_id>` and you get the same `t.me/c/...`
  URL back.
- **You want native scheduled posts (Telegram's own queue, not yours).**
  Userbot's `publish_to_channel(..., schedule_date=…)` uses Telegram's
  server-side scheduling; you can list / send-now / reschedule / edit /
  delete from MCP too.
- **You want to set a supergroup avatar / channel photo, change bot
  avatars, subscribe to channels, get user profiles, publish stories,
  forward with drop_author.** All Bot-API-impossible or
  Bot-API-painful.

## What the receiving operator gets

If you hand this bundle to another agent (Mila clone, SafiAI, Amir AI,
Хелен's project), they get:

| File | Purpose |
|------|---------|
| `SKILL.md` (this) | Overview + when-to-use + architecture |
| `installation/01-prerequisites.md` | Python 3.12, Telethon, Deepgram (optional), webhook receiver |
| `installation/02-architecture.md` | Userbot vs Bot API; MCP integration; voice-bridge flow |
| `installation/03-step-by-step.md` | Full fresh-install walkthrough |
| `installation/04-troubleshooting.md` | 8 known issues with fixes |
| `installation/05-security.md` | Session-file safety; secrets handling |
| `templates/server.py.template` | MCP server, paths placeholdered |
| `templates/voice_bridge.py.template` | Bridge handlers |
| `templates/voice_bridge_config.py.template` | Tenant loader |
| `templates/qr_reauth.py.template` | QR auth helper |
| `templates/tenant.toml.example` | Annotated tenant config |
| `templates/com.example.scanner.plist.template` | macOS launchd unit |
| `templates/scanner.service.template` | Linux systemd unit |
| `templates/requirements.txt` | Python dependencies |
| `templates/.env.example` | Environment-variable overrides |
| `examples/mcp-tool-usage.md` | How an agent calls each tool |
| `examples/voice-bridge-tenant-example.md` | Real-world tenant walkthrough |
| `examples/channel-scanning-recipes.md` | Common analysis patterns |

## MCP-tool inventory exposed by `server.py`

All return JSON or plain text and are safe to expose to an agent context:

**Channel reading (no chat membership needed for public)**
- `list_channels()` — channels in the configured Telegram folder
  (default `NEWS`).
- `get_messages(channel_username, chat_id, limit, hours)` — recent
  messages from a specific channel or chat, or the whole `NEWS` folder.
- `search_messages(query, chat_id, channel_username, hours, limit)` —
  keyword search.
- `list_my_chats(limit, only_channels, only_groups)` — all chats the
  userbot is in, with chat_ids and admin flags.
- `subscribe_to_channel(channel)` — join a public channel or follow an
  invite link.

**Forum supergroups**
- `list_forum_topics(channel, limit)` — discover topic ids (use before
  publishing to a topic).
- `set_chat_photo(channel, image_path|image_base64)` — change a
  supergroup / channel avatar.

**Publishing**
- `publish_to_channel(channel, text, image_path|image_base64,
  disable_notification, schedule_date, message_thread_id)` — post or
  schedule. Auto-converts Bot API markdown to Telethon dialect.
- `publish_story(text, image_path)` — userbot's own Story (needs
  Premium).
- `publish_channel_story(channel, image_path|image_base64, caption,
  privacy)` — channel Story (admin + post-stories permission).
- `forward_message(from_chat, message_id, to_chat, drop_author,
  drop_caption)` — cross-channel republishing.
- `pin_message(chat_id, message_id, notify, pm_oneside)` — pin in any
  chat where userbot has rights.

**Scheduled-post moderation queue**
- `list_scheduled(channel, limit)`
- `send_scheduled_now(channel, scheduled_id)`
- `delete_scheduled(channel, scheduled_id)`
- `reschedule_scheduled(channel, scheduled_id, new_schedule_date)`
- `edit_scheduled(channel, scheduled_id, new_text, new_image_*,
  new_schedule_date)`

**DMs + profiles**
- `send_dm(username, text)` — send to any user or bot.
- `read_dm_history(username, limit)` — read recent DM thread.
- `get_user_profile(username)` — full profile via `GetFullUserRequest`
  (bio, common-chats count, verified/premium/scam flags, last-seen).

**Media**
- `list_chat_media(chat_id, limit)` — find media message_ids and MIME
  info (helps when Bot API and MTProto ids disagree).
- `download_media(chat_id, message_id, dest_dir, filename)` — download
  any-size media (no 20 MB Bot API cap).

**Bots you own**
- `set_bot_avatar(bot_username, image_path)` — change a bot's profile
  photo from your account (no @BotFather chatting required).

**Health**
- `get_telegram_metrics()` — per-tool call counters, p50/p95/p99
  latency, error counts, uptime.

## Architecture

```
+-------------------------+
| Telegram (cloud)        |
| - public channels       |
| - your DMs              |
| - supergroups w/ forum  |
+-----------+-------------+
            | MTProto (TCP, Telethon)
            v
+-------------------------+
| telegram-scanner host   |    +-----------------------+
| Python 3.12 venv        |    | Tenant TOML files     |
|   server.py (MCP HTTP)  |<---| tenants/mila.toml     |
|   voice_bridge.py       |    | tenants/safiai.toml   |
|   voice_bridge_config   |    | tenants/helen.toml    |
|   :3002 streamable      |    +-----------------------+
+----+----------------+---+
     |                |
     | MCP tools      | synthetic Bot API Update POST
     | (HTTP, stdio)  |   { message: { chat, from, text, ... } }
     v                v
+----+--------+   +---+----------------+   +-----------------+
| NanoClaw    |   | NanoClaw install A |   | NanoClaw install B |
| agent       |<--+ webhook :3000       |   | webhook :3001      |
| containers  |   | normal agent path   |   | normal agent path  |
+-------------+   +---------------------+   +--------------------+
```

The bridge is one-way: events come in via Telethon, get downloaded /
transcribed / packaged, and POST into your install's normal Bot-API
webhook. Your agents don't even know the userbot exists — they see what
looks like a regular Telegram message with a transcript or a local file
path.

## Multi-tenancy in one paragraph

You don't need one Telethon login per install. The bridge loads every
`tenants/*.toml` at startup, opens each install's central SQLite
read-only, extracts every `messaging_groups.platform_id` matching
`telegram:-100%`, and builds a single `{chat_id -> tenant}` index.
Telethon subscribes to the union. When an event lands, the bridge looks
up the tenant for `event.chat_id` and POSTs to *that* tenant's webhook /
cache dir / Deepgram key. A 15-min refresh task keeps the index fresh.
Adding a new install is: drop `tenants/<name>.toml`, run `launchctl
kickstart` once.

## Provenance

Originates in `~/nanoclaw/telegram-scanner/`, a stand-alone git repo at
branch `main`. Reference commits:

- `2b1429c` — initial scanner (MCP + first publishing tools)
- `bf500ba` — voice bridge (Telethon → webhook)
- `c95d1fe` — tenant config loader
- `d09e3d4` — refactor bridge to per-tenant lookup
- `dd4d3fc` — first tenant config (`tenants/mila.toml`)
- `a0a4eee` — multi-tenant docs

NanoClaw-side memory tasks: #56 (QR re-auth), #64 (voice bridge
thread_id detection), #72/#73 (multi-tenant rollout), #76 (forum-mode
voice gap explained).

---

Read `installation/03-step-by-step.md` next to set up a fresh install,
or `examples/mcp-tool-usage.md` to see how an agent calls each tool.
