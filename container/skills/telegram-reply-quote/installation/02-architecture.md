# Architecture — how the pieces fit

## Telegram-side: the "quote" field

When a Telegram user selects a fragment of an old message before tapping
reply, the resulting `Message` object sent to the bot contains:

```jsonc
{
  "message_id": 12345,
  "text": "the user's new reply text",
  "reply_to_message": {
    "message_id": 12300,
    "text": "the full original message that was replied to"
  },
  "quote": {
    "text": "the exact fragment that was selected",
    "position": 42,
    "is_manual": true
  }
}
```

If no fragment was selected (plain reply, no highlight), the `quote` field
is absent — `reply_to_message` carries the full original.

## NanoClaw flow

```
                  ┌─────────────────────────────────────────┐
                  │ src/channels/telegram.ts                │
                  │   extractReplyContext(raw)              │
                  │     reads raw.reply_to_message.text     │
                  │     reads raw.quote?.text  ← THIS LINE  │
                  │     returns { text, sender, quote }     │
                  └─────────────────────────────────────────┘
                                     ↓
                  ┌─────────────────────────────────────────┐
                  │ src/channels/chat-sdk-bridge.ts         │
                  │   messageToInbound() applies the hook   │
                  │   stores serialized.replyTo on the row  │
                  └─────────────────────────────────────────┘
                                     ↓
                  ┌─────────────────────────────────────────┐
                  │ inbound.db messages_in.content (JSON)   │
                  │   { ..., "replyTo": { text, sender,     │
                  │                       quote }, ... }    │
                  └─────────────────────────────────────────┘
                                     ↓
                  ┌─────────────────────────────────────────┐
                  │ container/agent-runner/src/formatter.ts │
                  │   formatReplyContext(replyTo)           │
                  │     if quote → <quoted_message          │
                  │                  type="selected">       │
                  │     else      → <quoted_message>        │
                  └─────────────────────────────────────────┘
                                     ↓
                            [agent prompt]
```

## Two-state contract

| User action | `replyTo.text` | `replyTo.quote` | Rendered XML |
|---|---|---|---|
| Plain reply (no selection) | full original | empty/absent | `<quoted_message from="X">FULL</quoted_message>` |
| Reply with text selection | full original | selected fragment | `<quoted_message from="X" type="selected">SELECTED</quoted_message>` |

The full text is **always preserved** in the `replyTo.text` field — the
formatter just decides which to render based on `quote` presence. If you
ever need the full text alongside the selection (e.g. for a separate
context block), it's still on the inbound row.

## Why the `type="selected"` attribute matters

The agent's CLAUDE.md / system prompt can lean on this tag:

> When you see `<quoted_message type="selected">`, the user has highlighted
> exactly this fragment. Answer about this specific piece. Don't summarize
> the whole thread unless asked.

vs the plain `<quoted_message>` which means "user replied to this whole
thing — answer about it as a unit."

The semantic difference is the entire point of the skill.

## Token economics

A long message (say, an AI news digest) is often 800-1500 tokens. The user
typically wants to discuss one bullet, ~30 tokens. Without this skill, the
agent re-reads the full digest in every reply turn — wasteful and slows
compaction triggers.

With the skill, replies are O(selection_size), independent of the original
message length.
