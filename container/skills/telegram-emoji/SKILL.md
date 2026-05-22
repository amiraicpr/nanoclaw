---
name: telegram-emoji
description: >
  Two-way emoji communication between operator and a NanoClaw agent on Telegram.
  The agent reacts to inbound messages with 👀 (read receipt) and ✅/❌/🤔 (status
  signals). The operator long-presses Mila's outbound messages to add 👍/❌/❤️ —
  those reactions arrive back in the agent's prompt as `<reaction>` tags so she
  can read them as feedback. Includes silence-as-response semantics so quick
  thumbs-ups don't trigger an unwanted text reply.
trigger: emoji | reaction | реакция | acknowledge | silence-as-response | 👀 | 👍
---

# telegram-emoji — двусторонние emoji-сигналы оператор ↔ агент

## What this skill packages

Six pieces that together turn emoji into a cheap, fast feedback channel between
the operator and a Mila-style NanoClaw agent on Telegram:

**Outbound (agent → user):**

1. `add_reaction(messageId, emoji)` MCP tool in `core.ts` — already shipped on
   every Mila container. Lets the agent put a reaction on any inbound message.
2. `acknowledge-reactions` skill — teaches the agent to put 👀 on every inbound
   the moment it lands. Works like Slack's "seen" indicator: the user knows the
   agent received the message even before she replies.
3. The outbound delivery path — the agent writes a `messages_out` row with
   `{ operation: "reaction", messageId, emoji }`; the host's Chat SDK bridge
   converts that into a Bot API `setMessageReaction` call.

**Inbound (user → agent):**

4. Host adapter `src/channels/chat-sdk-bridge.ts` subscribes to Chat SDK's
   `onReaction` event. Writes a `kind='reaction'` row into `messages_in` with
   `trigger=1` so it wakes the container. **Commit `259e3b9`.**
5. `InboundMessage.kind` widened to include `'reaction'` in
   `src/channels/adapter.ts`. **Commit `259e3b9`.**
6. Container formatter (`formatter.ts`) renders the `kind='reaction'` row as
   `<reaction id=… sender=… emoji=… action=added|removed time=… />` so the
   agent reads it inside her prompt context. **Commit `970f4ce`.**

Plus the behavioural contract — the `acknowledge-reactions` `instructions.md`
covers what each inbound emoji means and the silence-as-response rule for 👍/✅.
**Commit `49b4ad2`.**

---

## Why this matters

Text replies are expensive — for the agent (tokens), for the operator
(attention), for the channel (scroll noise). Reactions are cheap. Once the
operator gets used to long-pressing instead of typing «ок, дальше», the dialog
gets faster on both sides.

Concretely, after this skill is installed the operator gets:

- **Instant ack.** Every message Mila receives gets 👀 within a second. The
  user knows she's working before any text comes back.
- **Status signal.** When Mila finishes she swaps 👀 → ✅ or ❌. No extra
  message needed.
- **Feedback without typing.** The operator long-presses Mila's reply and
  reacts: 👍 = «ок, дальше», ❌ = «не туда, переделай», ❤️ = «занеси в
  копилку». Mila reads the reaction in her next turn and acts accordingly.
- **Quiet by default.** A 👍 from the operator does **not** trigger a text
  reply — the skill encodes silence-as-response semantics. Mila just notes
  it and waits for the next real task.

---

## When to install

**Yes**, install for any group where:

- You're on Telegram (other channels covered by their own reaction skills —
  e.g. `add-reactions` for WhatsApp).
- The operator is a fast typer who already uses long-press-react in personal
  chats.
- The agent posts often enough that emoji feedback saves real keystrokes
  (~5+ Mila messages per day).

**No**, skip if:

- Your channel is mostly read-only one-way broadcasts.
- The bot can't set reactions in the target chat (some supergroups disable
  custom emoji; some restrict the bot's `can_set_reaction` permission).
- You're running on an older Telegram Bot API (< 7.0 from February 2024).

---

## Prerequisites

- NanoClaw v2 with the v3 group-container model (one container per agent
  group).
- `@chat-adapter/telegram` at a version that exposes `processReaction` and
  emits `ReactionEvent` through the Chat SDK.
- Telegram Bot API ≥ 7.0 (released Feb 2024) for inbound `message_reaction`
  updates.
- Bot configured with `message_reaction` (and ideally `message_reaction_count`)
  in `allowed_updates`.
- For inbound reactions to work in groups: the bot must be admin **or** the
  group must have «Reactions visible to all» enabled. Telegram is strict about
  this — see installation/04-troubleshooting.md.

---

## Installation

Walk through `installation/01-prerequisites.md` → `02-architecture.md` →
`03-step-by-step.md`. If something breaks, `04-troubleshooting.md` covers the
five failure modes we hit in production.

The receiver's install will already have most of the pieces:

- `add_reaction` MCP tool — almost certainly already wired (it shipped with
  NanoClaw v2 core; verify with `grep "name: 'add_reaction'" container/agent-runner/src/mcp-tools/core.ts`).
- Outbound delivery path for reactions — same, already wired in `chat-sdk-bridge.ts`.

The new bits this skill adds:

- The `onReaction(...)` handler in `chat-sdk-bridge.ts` (so inbound reactions
  are forwarded — many forks have the outbound half but not the inbound half).
- `'reaction'` kind in `InboundMessage` / `InboundEvent` types.
- `formatReactionMessage()` renderer in the container formatter.
- The `acknowledge-reactions` skill folder.
- A line in each target group's `container.json` to enable
  `acknowledge-reactions`.
- Optional: per-group emoji vocabulary in `CLAUDE.local.md`
  (see `examples/reaction-vocabulary.md`).

---

## Files in this skill

```
SKILL.md                                       — this file
installation/
  01-prerequisites.md                          — versions, allowed_updates, perms
  02-architecture.md                           — outbound and inbound flow diagrams
  03-step-by-step.md                           — concrete install walkthrough
  04-troubleshooting.md                        — the 5 issues we hit in prod
templates/
  onReaction-handler.ts.snippet                — chat-sdk-bridge.ts patch
  reaction-formatter.ts.snippet                — formatter.ts patch
  acknowledge-reactions-instructions.md.template — drop-in skill content
  add-reaction-mcp-tool.ts.snippet             — reference (already in core.ts)
  allowed-updates-config.json.example          — Bot API config
examples/
  reaction-vocabulary.md                       — proposed emoji → semantics map
  silence-as-response-flow.md                  — three example conversations
```

---

## Source-of-truth commits

If you want to read the original change in context, `git show` these on a
clean Mila install:

- `259e3b9` — `feat(reactions): forward inbound emoji reactions from Chat SDK to router`
- `970f4ce` — `feat(formatter): render kind='reaction' inbound rows as <reaction> tags`
- `49b4ad2` — `docs(acknowledge-reactions): show <reaction> prompt shape, clarify silence-as-response`

Together those three commits are ~150 lines of real code + docs. Everything in
this skill is packaging — no new ideas, just a portable install of what
already shipped on Mila.
