# Reaction vocabulary

Proposed semantics for each emoji in two-way operator ↔ agent communication
on Telegram. Treat this as a starting point — every group can override in
`CLAUDE.local.md`.

## Agent → user (outbound, via `add_reaction`)

| Emoji | Meaning | When the agent uses it |
|-------|---------|-------------------------|
| 👀 | «принял, обрабатываю» (read receipt) | Immediately on every inbound message. Replaced by ✅ / ❌ when done. |
| ✅ | «сделано, успех» | Before the final text reply, or as the only signal if the task needed no reply. |
| ✓ | (same as ✅) | Some libraries normalise ✓ → ✅; treat them identically. |
| ❤️ | «отметила как важное» | When the user shared something worth keeping (preference, fact, name). Mila also writes it to `CLAUDE.local.md` / wiki. |
| 🔥 | «especially noted» | Stronger version of ❤️. Used sparingly. |
| 🤔 | «думаю, нужно уточнение» | When the agent is about to follow up with a clarifying question. |
| ❌ | «не получилось» | When the agent failed and is about to explain why. |

Only ONE reaction per message from the bot — Telegram replaces, not stacks.

## User → agent (inbound, parsed by the `acknowledge-reactions` skill)

| Emoji | Meaning | Agent's response |
|-------|---------|-------------------|
| 👍 | «одобряю, продолжай» | **Silence.** Don't reply with text. Note the approval and move on. |
| ✅ | «верно, утверждено» | Same as 👍 — silence-as-response. |
| ❤️ | «это важно — занеси в копилку» | Save the relevant fact to `CLAUDE.local.md` / wiki. No text reply needed (✅ reaction back is enough acknowledgement). |
| 🔥 | «особенно понравилось» | Same as ❤️ — save to memory. Also worth noting which APPROACH was used so it can be repeated. |
| 😍 | (same as 🔥) | Save with extra emphasis. |
| 🤔 | «думаю, не торопи» / «есть сомнение» | **Send a proactive follow-up.** Ask «что смущает?» or offer a concrete alternative. Don't wait — the user signalled hesitation. |
| 🎯 | «точно, в этом направлении» | Continue the current line of work. No text reply needed; treat as encouragement. |
| ❌ | «откати / не делай так / переделай» | Apologise briefly («поняла, сворачиваю»). Ask what the user wants instead. STOP the current direction. |
| 💩 | «совсем не туда» | Same as ❌ but stronger. Use more contrite language. |
| 👎 | «не согласен» | Same as ❌. |
| 👀 | «я смотрю» | No action required. Some users react 👀 to silently acknowledge they've seen the agent's message. Not a command. |

## Per-group overrides

Override in the group's `CLAUDE.local.md` when the project has specific
needs. Examples:

**For a content-channel manager group:**

```markdown
## Reaction overrides

- ❤️ on a draft = «пост хорош, публикуй». Don't save, just publish.
- 🔥 on a draft = «опубликуй СЕЙЧАС, не жди cron». Trigger publish_now path.
- 🎯 on a draft = «доработай в этом направлении» (not «approved»). Iterate.
```

**For a customer-service group:**

```markdown
## Reaction overrides

- 👍 on a draft reply = «отправь как есть».
- 🤔 on a draft reply = «слишком жёстко / слишком мягко — переформулируй».
- ❌ on a draft reply = «не отвечай этому клиенту вообще, я сам».
```

The overrides supplement the defaults — Mila reads both files and the
per-group rule wins on conflicts.
