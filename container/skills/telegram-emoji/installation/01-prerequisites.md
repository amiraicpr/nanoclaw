# 01 — Prerequisites

Before you start, verify every item below. The skill assumes them — there are no
graceful fallbacks for missing pieces.

## NanoClaw version

- v2 (not v1). The v1 channel layer didn't have the Chat SDK abstraction and
  the outbound flow is different — none of the patches in this skill apply.
- v3 group-container model preferred (one container per agent group). The
  formatter patch is in `container/agent-runner/src/formatter.ts`; under v2
  pre-group-container it lives in the same place, but the behaviour of
  «one inbound reaction wakes one container» relies on the v3 router. If
  you're on v2 pre-group-container, the reaction will still wake the right
  session — it just costs more container memory churn.

Check:

```bash
grep -l "container-runner-v3" src/index.ts && echo "v3 ok" || echo "v2 pre-v3"
```

## Chat SDK / Telegram adapter

- `@chat-adapter/telegram` must expose `processReaction(...)` internally and
  the parent `chat` object must emit `ReactionEvent` via `chat.onReaction(cb)`.
- Verify in `node_modules`:
  ```bash
  grep -l "onReaction" node_modules/@chat-sdk/core/dist/*.d.ts
  grep -l "ReactionEvent" node_modules/@chat-adapter/telegram/dist/*.d.ts
  ```
- If either is missing — upgrade your Chat SDK and adapter packages. The
  feature landed in Chat SDK 2.x; if you're on 1.x reaction events won't fire.

## Telegram Bot API

- Bot API ≥ 7.0 (released February 2024). Inbound `message_reaction` updates
  did not exist before that. Mila is on Bot API 7.4+.
- The Bot API version is determined by Telegram's servers, not by your code —
  but the grammy / telegraf / your-library version dictates whether the new
  update types are typed and parsed. Bump your bot library to one released
  after Feb 2024.

## allowed_updates

Telegram only pushes the update types you opt in to. By default `message_reaction`
is **excluded** even from the «all updates» set — you must list it explicitly.

Required entries (full canonical list — copy as-is into your bot init):

```json
[
  "message",
  "edited_message",
  "channel_post",
  "edited_channel_post",
  "callback_query",
  "message_reaction",
  "message_reaction_count"
]
```

- `message_reaction` — per-user reactions in chats where the bot can see
  individual reactors (DMs, small groups, groups where bot is admin).
- `message_reaction_count` — anonymous aggregated counts in big groups /
  channels. Optional but cheap.

The exact form depends on your library. For grammy:

```typescript
bot.start({
  allowed_updates: [
    'message',
    'edited_message',
    'channel_post',
    'edited_channel_post',
    'callback_query',
    'message_reaction',
    'message_reaction_count',
  ],
});
```

In nanoclaw, this lives in whichever file owns `bot.start(...)` — typically
`src/channels/telegram.ts` if you ship a native Telegram adapter, otherwise
inside the Chat SDK Telegram adapter's `connect()`.

See `templates/allowed-updates-config.json.example` for the literal JSON.

## Bot permissions in the target chat

For inbound user reactions to actually reach your bot:

- **DM (one-on-one)**: works out of the box.
- **Small group (≤ 199 members)**: bot must have «Read All Messages» privacy
  mode disabled, OR be an admin. Reactions to messages other than the bot's
  own follow the same privacy rules as text — your bot mostly cares about
  reactions on its own outbound, which always reach.
- **Supergroup (200+ members) and channel**: bot must be an admin. Reactions
  on the bot's own messages reach via `message_reaction` if the bot is admin
  and the chat allows reactions.
- **Forum-mode supergroup with topics**: works the same as supergroup; topic
  id is preserved in `event.thread.id`.

If unsure: in Telegram, open chat → bot → "Bot permissions" → confirm
«Can read messages» is on (for DMs/small groups) or «Admin» is enabled (for
supergroups/channels).

## acknowledge-reactions skill enabled

The skill lives at `container/skills/acknowledge-reactions/`. It's enabled
per-agent-group via the group's `container.json`:

```json
{
  "skills": [
    "acknowledge-reactions",
    "..."
  ]
}
```

If your install lists skills in a different place (some forks have moved this
to a DB column or a per-group `skills.json`) — enable it there. The skill
folder is referenced by name.

---

Next: [02-architecture.md](02-architecture.md) for the data flow.
