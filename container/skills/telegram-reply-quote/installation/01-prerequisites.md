# Prerequisites

Before applying the telegram-reply-quote skill, verify these are in place.

## 1. NanoClaw v2 with Chat SDK bridge

```bash
ls src/channels/chat-sdk-bridge.ts
```

If missing, your install predates the Chat SDK migration and this skill
won't slot in cleanly — it relies on the bridge's `ReplyContext` interface
and `extractReplyContext` config hook.

## 2. Telegram channel adapter

```bash
ls src/channels/telegram.ts
```

If missing, install the Telegram channel skill first (`/add-telegram` from
the `channels` branch).

## 3. Bot API 7.0+

Released February 2024. The `quote.text` field on incoming `Update` payloads
only appears on 7.0+. Check by hitting `getMe`:

```bash
curl -s "https://api.telegram.org/bot${BOT_TOKEN}/getMe" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d)'
```

If the bot was created before Feb 2024 and never updated, you may still be
on an older API surface — Telegram auto-upgrades bots so this is rarely a
real concern.

## 4. Formatter is the v2 version

```bash
grep -n "formatReplyContext" container/agent-runner/src/formatter.ts
```

Should find a function definition. If the file is from a much older v2
fork and has a different name, look for whatever renders `<quoted_message>`
and adapt the edit.

## 5. Chat SDK adapter version

```bash
grep '"@chat-adapter/telegram"' container/agent-runner/package.json
```

Any version that ships `processNewMessage` is fine. The `raw` field on the
SDK's `ChatMessage` (which our adapter extracts via `extractReplyContext`)
is stable across recent versions.

## What we do NOT need

- No new database tables
- No new MCP tools
- No env-var changes
- No new package dependencies

This skill is purely two small code edits in two files.
