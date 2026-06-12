# NanoClaw plugin — Chat Moderator

A standalone MTKruto-userbot daemon that moderates Telegram discussion
groups linked to your channels. Three responsibilities in one process:

1. **Welcome new members** — when someone joins a configured group, send
   a brief greeting reply mentioning them, auto-delete after a configurable
   delay so the chat stays clean.
2. **Hybrid spam moderation** — regex-based quick check on every message;
   only escalate to Claude Haiku for grey-area (long, unusual). Delete
   spam + alert an ops chat with reason and snippet.
3. **Engagement metrics collector** — every N hours, poll views / forwards
   / reactions for the last M posts in each configured channel via MTProto
   and store them in `data/engagement.db`. Builds a historical time series
   you can chart later.

The daemon reads a JSON config file (see `config.example.json`) so it
generalizes across installs — pass `CHAT_MODERATOR_CONFIG=/abs/path/to/config.json`
when starting.

## Stack

| Concern | Choice |
|---|---|
| Runtime | Bun |
| Telegram client | `@mtkruto/node` (MTProto userbot) |
| State | local SQLite (`data/engagement.db`) |
| LLM fallback | OpenRouter → Claude Haiku 4.5 |
| Process supervisor | launchd (KeepAlive=true) on macOS |

## Why MTKruto userbot, not Bot API

Bot API's `getUpdates` is single-consumer per bot. If NanoClaw's main
chat-adapter is polling the same bot, we'd race. MTKruto uses an
independent MTProto session for a **user** account (e.g. `@amiraicpr`)
that's been made admin in the discussion groups. No conflict with any
bot polling.

## Setup

### 1. Userbot session

You need a Telegram **user** account (not a bot) that is made admin in
every discussion group you want to moderate. Permissions needed: can
delete messages, can pin (for welcome auto-cleanup).

If you don't already have a userbot session for NanoClaw:
1. Create a Telegram app at https://my.telegram.org → note `api_id` + `api_hash`
2. Put them in `.env`:
   ```
   TELEGRAM_USERBOT_API_ID=12345
   TELEGRAM_USERBOT_API_HASH=abcdef...
   ```
3. First-time sign-in: run the daemon once — it'll prompt for phone + code
   in the terminal. Session is stored at `~/.nanoclaw-secrets/telegram-userbot/`.

### 2. Config file

Copy `config.example.json` to wherever you want (e.g. `config.tashkent.json`)
and fill in:
- `userbot.session_dir` — where MTKruto stores the session
- `userbot.env_file` — `.env` with API id + hash
- `alerts.chat_id` — Telegram chat for moderation alerts (your ops room)
- `discussion_groups[]` — one entry per group: chat_id, language,
  welcome template, moderation policy
- `spam_patterns[]` — regex patterns to drop (id, pattern, flags, reason)
- `engagement.channels[]` — channels to poll for views/forwards/reactions

### 3. launchd plist (macOS)

Copy `launchd/com.cpr.chat-moderator.plist.example` to
`~/Library/LaunchAgents/`, edit the paths, and:
```bash
launchctl load ~/Library/LaunchAgents/com.<your>.chat-moderator.plist
```

Daemon will auto-restart on crash (ThrottleInterval 30s).

### 4. Verify

```bash
tail -f /your/log/path/chat-moderator.out.log
```
You should see `daemon ready — listening on N discussion groups`.

## Integration with NanoClaw

The plugin operates independently — no NanoClaw host code knows about it.
The agent CAN know about it via the companion skill at
`container/skills/chat-moderator/SKILL.md` — install that skill into a
container and the agent can: read current config, add/remove patterns,
check moderation stats, edit welcome text, view engagement data.

## Data layout

```
plugins/chat-moderator/
├── README.md
├── config.example.json
├── config.tashkent.json   ← real install (gitignored if sensitive)
├── src/daemon.ts          ← entry point
├── launchd/
│   └── com.cpr.chat-moderator.plist.example
└── data/
    └── engagement.db      ← runtime SQLite (gitignored)
```

## Engagement schema

```sql
CREATE TABLE post_metrics (
  channel_id    TEXT NOT NULL,
  message_id    INTEGER NOT NULL,
  collected_at  TEXT NOT NULL,   -- ISO timestamp
  rubric        TEXT,
  views         INTEGER,
  forwards      INTEGER,
  reactions     INTEGER,
  PRIMARY KEY (channel_id, message_id, collected_at)
);
```

Each snapshot is its own row — historical view-count curves are queryable
by `SELECT collected_at, views FROM post_metrics WHERE channel_id=? AND message_id=? ORDER BY collected_at`.

## Operating costs

- Bot API calls (alerts only) — free
- MTProto userbot polling — free (your account)
- LLM moderation calls — only for messages >60 chars that pass regex
  → ~$0.001 each, maybe 5-50/day in a small group = $0.005-$0.05/day
- Engagement collector — free (MTProto getMessages)
