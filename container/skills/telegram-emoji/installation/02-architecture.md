# 02 — Architecture

Two flows: outbound (agent reacts to user) and inbound (user reacts to agent).
They share zero code — the outbound path goes through `messages_out`, the
inbound path through `messages_in`. The only common point is the Telegram bot.

---

## Outbound flow — agent → user reaction

```
[Mila, inside container]
  └─ calls MCP tool add_reaction(messageId: 22, emoji: "👀")
       │
       ▼
[container/agent-runner/src/mcp-tools/core.ts: addReaction]
  └─ resolves seq #22 → platform message id (e.g. "tg:33823108:11705")
  └─ writes messages_out row:
       kind        = 'chat'
       platform_id = routing.platform_id
       channel     = 'telegram'
       content     = JSON {
         operation: "reaction",
         messageId: "tg:33823108:11705",
         emoji:     "👀"
       }
       │
       ▼
[host: src/delivery.ts polls messages_out]
  └─ sees content.operation === "reaction"
  └─ routes to the adapter's reaction handler
       │
       ▼
[src/channels/chat-sdk-bridge.ts deliver path]
  └─ calls chat.setReaction({ messageId, emoji })
       │
       ▼
[@chat-adapter/telegram]
  └─ calls Bot API setMessageReaction(chat_id, message_id, reaction=[{type:'emoji', emoji:'👀'}])
       │
       ▼
[Telegram servers]
  └─ visible reaction on Mila's last message → user sees 👀
```

**Notes on the outbound path:**

- `add_reaction` accepts either a real emoji (`"👍"`) or an English alias
  (`"thumbs_up"`, `"check"`, `"heart"`). See `EMOJI_ALIAS` in
  `container/agent-runner/src/mcp-tools/core.ts` — Mila normalises in the
  container so the host doesn't have to.
- The `platformId` you receive from the seq lookup can have three segments
  (`tg:chat:msg:topic` in forum-mode supergroups). The reaction handler trims
  to two via `platformId.split(':').slice(0, 2).join(':')` — confirmed in
  `core.ts:325` — otherwise Telegram rejects the reaction.
- Calling `add_reaction` repeatedly on the same message replaces the previous
  reaction (Telegram only supports one reaction per bot per message). So
  `👀 → ✅` is a single replacement, not two reactions.
- Telegram enforces a whitelist of allowed bot reactions. The exact list is
  visible in Telegram's standard reaction picker. Safe set:
  `👀 ✅ 👍 👎 ❤️ 🔥 🤔 😢 😱 🎉 ⚡ ❌ 💩`. Non-whitelisted emoji are silently
  dropped by Telegram — no error, just no reaction.

---

## Inbound flow — user → agent reaction

```
[User]
  └─ long-presses Mila's message in Telegram → picks 👍
       │
       ▼
[Telegram servers]
  └─ pushes message_reaction Update to bot's webhook / long-poll
     (requires "message_reaction" in allowed_updates)
       │
       ▼
[@chat-adapter/telegram]
  └─ parses MessageReactionUpdated → calls chat.processReaction(...)
  └─ Chat SDK emits ReactionEvent { messageId, emoji, rawEmoji, added, user, thread }
       │
       ▼
[src/channels/chat-sdk-bridge.ts: chat.onReaction handler]   ← installed by this skill (commit 259e3b9)
  └─ builds InboundMessage:
       kind        = 'reaction'
       isMention   = true            (so mention-mode wirings wake)
       content     = {
         reactedMessageId: event.messageId,
         emoji:            event.emoji,
         rawEmoji:         event.rawEmoji,
         added:            true,
         author:           { userId, fullName },
         sender:           "Шахруз",
         text:             ""        (so categorizers don't read it as a command)
       }
  └─ calls setupConfig.onInbound(channelId, threadId, inbound)
       │
       ▼
[src/router.ts]
  └─ resolves messaging group + agent group + session
  └─ writes messages_in row with kind='reaction' and trigger=1
  └─ wakes the container (file touch on .heartbeat)
       │
       ▼
[container/agent-runner: multi-poll picks up new messages_in row]
  └─ container/agent-runner/src/formatter.ts: formatReactionMessage()   ← installed by this skill (commit 970f4ce)
  └─ renders:
       <reaction id="42" sender="Шахруз" emoji="👍" action="added" time="...">
         Шахруз added 👍 on message tg:33823108:11705
       </reaction>
       │
       ▼
[Mila, inside the prompt]
  └─ reads <reaction> tag
  └─ applies acknowledge-reactions skill rules (commit 49b4ad2):
       - 👍 / ✅ / ❤️ → silence (don't reply, just note)
       - ❌ / 💩       → apologise + ask for alternative
       - ❤️ / 🔥       → mark important in CLAUDE.local.md
       - 🤔            → send proactive follow-up question
```

---

## Idempotency and dedup

Two sources of duplicate reaction events to worry about:

1. **Same user re-reacts.** Telegram replaces, not stacks. You'll get one
   event for the old reaction removed and one for the new added — two rows in
   `messages_in`. That's expected. Mila reads them in order.

2. **Network retry.** Telegram occasionally redelivers updates. The bridge
   composes a deterministic id: `rx:<messageId>:<senderId>:<emoji>:<action>:<timestamp>`.
   The timestamp prevents collisions across rapid add/remove cycles but means
   genuine retries WITHIN the same millisecond would dedupe on the
   `messages_in` PRIMARY KEY. In practice retries arrive seconds apart, so
   they're stored as separate rows — but the `<reaction>` tag is idempotent
   for the agent (she sees «Шахруз added 👍» twice and treats it as one
   signal).

For the count-only update (`message_reaction_count`), we currently don't wire
a handler — only `message_reaction` (per-user) drives the agent. If you want
to expose anonymised reaction counts (e.g. in a big channel where you can't
see who reacted), wire a separate `onReactionCount` handler with a different
inbound `kind`.

---

## Where `add_reaction` already lives

`container/agent-runner/src/mcp-tools/core.ts` — the `addReaction` tool
(definition at the bottom of the file, registered via
`registerTools([..., addReaction])`). This shipped with NanoClaw v2 core, so
your install almost certainly has it. The skill `templates/` folder includes
the snippet purely as reference — if your `core.ts` already exports it, skip
the patch.

---

Next: [03-step-by-step.md](03-step-by-step.md) for the install steps.
