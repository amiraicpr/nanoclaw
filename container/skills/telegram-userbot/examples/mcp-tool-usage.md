# MCP tool usage examples

How an agent calls each MCP tool. JSON-RPC bodies shown — your agent
SDK will wrap these for you.

## `list_my_chats` — discover what the userbot can see

```json
{"method": "tools/call", "params": {
  "name": "list_my_chats",
  "arguments": {"limit": 200, "only_groups": true}
}}
```

Returns JSON like:

```json
{
  "chats": [
    {"id": -1003766101438, "type": "supergroup", "title": "Mila Inner Circle",
     "username": null, "unread_count": 0, "is_admin": true},
    {"id": -1001234567890, "type": "supergroup", "title": "Marketing Team",
     "username": "marketing_team", "unread_count": 3, "is_admin": false}
  ],
  "total": 2
}
```

Use this as the entrypoint when you don't know which chat ids to target.

## `list_forum_topics` — discover topic ids in a forum supergroup

```json
{"method": "tools/call", "params": {
  "name": "list_forum_topics",
  "arguments": {"channel": "-1003766101438", "limit": 50}
}}
```

Returns:

```json
{
  "chat_id": -1003766101438,
  "chat_title": "Mila Inner Circle",
  "is_forum": true,
  "topic_count": 5,
  "topics": [
    {"id": 1, "title": "General", "hidden": false, "closed": false,
     "top_message": 1024, "from_user_id": null, "icon_emoji": null},
    {"id": 142, "title": "Voice notes", "hidden": false, "closed": false,
     "top_message": 800, "from_user_id": 99999999, "icon_emoji": null},
    {"id": 156, "title": "Reading list", "hidden": false, "closed": false,
     "top_message": 712, "from_user_id": 99999999, "icon_emoji": null}
  ]
}
```

The "General" topic always has id=1. Other ids are assigned at topic
creation and don't change.

## `get_messages` — recent messages from a channel

```json
{"method": "tools/call", "params": {
  "name": "get_messages",
  "arguments": {"chat_id": "-1003766101438", "limit": 30, "hours": 48}
}}
```

Returns a formatted text block with timestamp + channel title + first
300 chars + URL per message.

## `search_messages` — keyword search across one chat or the NEWS folder

```json
{"method": "tools/call", "params": {
  "name": "search_messages",
  "arguments": {"query": "Octofunnel", "hours": 168, "limit": 100}
}}
```

With no `chat_id` or `channel_username`, it searches every channel in
the configured `TELEGRAM_FOLDER_NAME` (default `NEWS`).

## `publish_to_channel` — post or schedule a message

Post immediately, with an image:

```json
{"method": "tools/call", "params": {
  "name": "publish_to_channel",
  "arguments": {
    "channel": "mychannel",
    "text": "Новый пост *с жирным* и [ссылкой](https://example.com)",
    "image_base64": "iVBORw0KGgo..."
  }
}}
```

Schedule for later, into a specific forum topic:

```json
{"method": "tools/call", "params": {
  "name": "publish_to_channel",
  "arguments": {
    "channel": "-1003766101438",
    "text": "Утренний дайджест",
    "schedule_date": "2026-05-18T05:00:00Z",
    "message_thread_id": 156
  }
}}
```

Note `text` accepts Bot-API style markdown (single `*bold*`, `_italic_`).
The server auto-converts to Telethon's dialect.

## `download_media` — bypass the 20 MB Bot API cap

```json
{"method": "tools/call", "params": {
  "name": "download_media",
  "arguments": {
    "chat_id": "-1003766101438",
    "message_id": 987,
    "dest_dir": "/workspace/global/wiki/downloads",
    "filename": "vlog-2026-05-17"
  }
}}
```

`/workspace/global/...` is auto-translated to a host path. Returns
`{"path": "/host/path/vlog-2026-05-17.mp4", "size": 142857600}`.

## `set_chat_photo` — change a supergroup avatar

```json
{"method": "tools/call", "params": {
  "name": "set_chat_photo",
  "arguments": {
    "channel": "-1003766101438",
    "image_base64": "iVBORw0KGgo..."
  }
}}
```

Userbot must be admin with `can_change_info`. Prefer `image_base64` over
`image_path` from container-side callers.

## `list_scheduled` + moderation queue

```json
{"method": "tools/call", "params": {
  "name": "list_scheduled",
  "arguments": {"channel": "mychannel", "limit": 50}
}}
```

```json
{"method": "tools/call", "params": {
  "name": "send_scheduled_now",
  "arguments": {"channel": "mychannel", "scheduled_id": 234}
}}
```

```json
{"method": "tools/call", "params": {
  "name": "reschedule_scheduled",
  "arguments": {
    "channel": "mychannel",
    "scheduled_id": 234,
    "new_schedule_date": "2026-05-18T18:00:00Z"
  }
}}
```

Use case: agent drafts posts and pushes them to Telegram's scheduled
queue; operator reviews in the Telegram app; agent
`send_scheduled_now()` after operator approves via a reaction or a
chat message.

## `get_user_profile` — lead research

```json
{"method": "tools/call", "params": {
  "name": "get_user_profile",
  "arguments": {"username": "shakhruz"}
}}
```

Returns bio, common-chats count, premium / verified / scam flags, last
seen (subject to the user's privacy settings).

## `get_telegram_metrics` — health check

```json
{"method": "tools/call", "params": {"name": "get_telegram_metrics", "arguments": {}}}
```

Returns per-tool call counts, p50/p95/p99 latencies, error counts,
uptime. Useful for "is the userbot healthy?" inline checks.

## Container-side wrappers (NanoClaw-specific)

If your install uses the agent-runner from `mila-nanoclaw`, two
additional MCP tools live container-side and consume the userbot
tools internally:

- `read_topic_activity(thread_id, limit, hours)` — convenience wrapper
  around `get_messages` scoped to the active group's chat_id and the
  given topic.
- `inject_topic_message(thread_id, text)` — wraps `publish_to_channel`
  with the active group's chat_id and writes the inbound back to the
  agent's queue so the agent sees its own message.

See `container/agent-runner/src/mcp-tools/supervisor.ts` in the
NanoClaw repo for the source.
