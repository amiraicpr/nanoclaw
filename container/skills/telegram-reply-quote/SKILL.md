---
name: telegram-reply-quote
description: >
  Surface the user's Telegram "reply with selected text" gesture to the agent
  prompt, so the agent sees the exact fragment the user pointed at instead of
  the whole original message. Maps Bot API 7.0+ `quote.text` field through the
  Chat SDK bridge into the `<quoted_message type="selected">` XML tag in
  prompt rendering. Falls back to full reply text when no selection was made.
when_to_use: |
  Apply when you have:
  - A NanoClaw v2 install with the Chat SDK bridge architecture
  - Telegram channel adapter present (`src/channels/telegram.ts`)
  - Bot API 7.0+ (released Feb 2024) — required for `quote.text` field
  - Agents that read long messages from the operator and need to know which
    sentence/paragraph was being asked about

  Do NOT apply when:
  - You're on Bot API < 7.0 (the field doesn't exist; passthrough is a no-op,
    so applying anyway is fine, just no benefit)
  - You don't use the Chat SDK bridge (e.g. direct grammy/telegraf install)
authors:
  - Mila Admin (mila-nanoclaw) — packaged 2026-05-22
related_commits:
  - "d8e497f feat(formatter): use selected quote fragment when present, not full reply text"
---

# Telegram Reply Quote — give the agent the user's actual focus

## The problem

When a user replies to a long agent message in Telegram, they often select a
specific phrase first ("highlight this sentence → swipe right → reply"). That
selection is the bit they want to talk about — not the whole previous reply.

Without this skill: agent sees the *entire* original message wrapped in
`<quoted_message from="X">...</quoted_message>`. It has to guess which part
the user actually means.

With this skill: agent sees only the selected fragment, tagged
`<quoted_message from="X" type="selected">...`. Unambiguous.

## What this skill ships

Two pieces:

1. **Adapter capture** (`src/channels/telegram.ts`) — reads `raw.quote.text`
   from the Telegram update payload alongside `raw.reply_to_message`, returns
   it as `ReplyContext.quote` (already in the upstream Chat SDK bridge
   interface).

2. **Formatter switch** (`container/agent-runner/src/formatter.ts`) — when
   `replyTo.quote` is non-empty, render the quote with
   `type="selected"`. Otherwise fall back to `replyTo.text` (full message).

That's it. ~15 lines of code total across the two files. No new tables, no
new MCP tools, no new dependencies.

## Why it matters

Token efficiency: a long message can be 500+ tokens. Selecting one sentence
trims to ~20 tokens of context — significant on a busy v3 container running
many sessions.

UX clarity: the agent stops guessing. Replies are more focused, fewer
"could you clarify which part?" round-trips.

## Architecture

```
[Telegram client]
    ↓ user selects text + swipes-reply
[Telegram Bot API]
    ↓ Update with raw.quote.text + raw.reply_to_message
[src/channels/telegram.ts extractReplyContext]
    ↓ returns ReplyContext { text, sender, quote }
[Chat SDK bridge — messageToInbound]
    ↓ stores serialized.replyTo on the inbound row
[container/agent-runner/src/formatter.ts formatReplyContext]
    ↓ if quote: render <quoted_message type="selected">
    ↓ else: render <quoted_message> (full text)
[Agent prompt]
```

## Installation

Three documents under `installation/`:

1. `01-prerequisites.md` — what your install must already have
2. `02-architecture.md` — how the pieces fit
3. `03-step-by-step.md` — the actual edits

One troubleshooting note under `installation/04-troubleshooting.md`.

## Templates

- `templates/extract-reply-context.ts.snippet` — the Telegram adapter function
- `templates/format-reply-context.ts.snippet` — the formatter switch

## Example

See `examples/before-after.md` for a side-by-side rendering.

## Reference

Source commit: `d8e497f` (mila-nanoclaw, branch migrate/v1-to-v2,
shakhruz/milagpt_nanoclaw). Touches 1 file, +14/-1 lines.
