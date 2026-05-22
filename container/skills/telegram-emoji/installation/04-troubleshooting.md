# 04 — Troubleshooting

Five failure modes we hit in production while landing this on Mila. Run
through them top-to-bottom — they're in rough order of frequency.

---

## 1. «User reactions never appear in Mila's context»

**Symptom:** the operator reacts to Mila's message with 👍. Mila does nothing.
Next turn, the prompt shows no `<reaction>` tag.

**Most likely cause:** the `onReaction` handler isn't wired in
`src/channels/chat-sdk-bridge.ts`. The Telegram adapter is parsing the update
and the Chat SDK is firing `ReactionEvent`, but nothing is subscribing. The
event evaporates.

**Check:**

```bash
grep "chat.onReaction" src/channels/chat-sdk-bridge.ts
```

If empty — re-apply the patch from `templates/onReaction-handler.ts.snippet`.
Reference commit `259e3b9`.

**Second cause:** handler is wired but the formatter doesn't render
`kind='reaction'`. The row reaches `messages_in`, wakes the container, but
the agent sees an empty prompt.

**Check:**

```bash
grep "formatReactionMessage" container/agent-runner/src/formatter.ts
```

If empty — re-apply the formatter patch (commit `970f4ce`).

**Third cause:** `allowed_updates` doesn't include `message_reaction`.
Telegram never pushes the event in the first place.

**Check the host log:** with `allowed_updates` correct, you should see the
adapter receive *something* per reaction (even just a debug log). If the log
is completely silent, the Bot API isn't sending the update.

---

## 2. «Mila reacts to every message and it gets spammy»

**Symptom:** every operator message gets 👀, but it feels noisy — especially
in supergroups where multiple Milas all 👀 the same operator message.

**Cause:** `acknowledge-reactions` is too eager. The skill's
`instructions.md` defaults to «react on every inbound», which is right for
DM channels and wrong for shared supergroups.

**Fix per group:** in the group's `CLAUDE.local.md`, override:

```markdown
## Reactions

This group is a shared supergroup — don't auto-👀 every message. Only react
when you're the addressed agent (the message mentions you or replies to one
of your previous messages). Use 👀 for messages where you're going to take >5s
to respond; skip it for quick acknowledgements.
```

The fragment supplements the skill — Mila reads both and the per-group rule
wins on conflicts.

---

## 3. «`add_reaction` works but no reaction appears on Telegram»

**Symptom:** the agent calls `add_reaction({ messageId, emoji })`, the
`messages_out` row is written, no errors anywhere — but the reaction never
shows up in the chat.

**Cause A — Bot API too old.** Reactions need Bot API ≥ 7.0. If you're using
an old grammy/telegraf version, the API call may be silently no-op'd.

**Cause B — non-whitelisted emoji.** Telegram only allows reactions from a
fixed set (the one visible in the standard reaction picker). The agent might
pick `🦄` or some other emoji not on the list. Telegram returns 200 OK and
does nothing. The safe set is: `👀 ✅ 👍 👎 ❤️ 🔥 🤔 😢 😱 🎉 ⚡ ❌ 💩`.

**Cause C — `can_set_reaction` permission missing.** In supergroups and
channels, the bot must have admin rights AND the chat must have reactions
enabled. Open the chat settings in Telegram → Permissions → check
«Send reactions».

**Cause D — three-segment `platform_id` not trimmed.** In forum-mode
supergroups the platform id is `tg:chat:msg:topic`. Bot API's
`setMessageReaction` expects two segments. `core.ts` already trims via
`platformId.split(':').slice(0, 2).join(':')` — if you've reimplemented the
add_reaction tool yourself, copy that trim.

**Check:** look at `logs/nanoclaw.log` around the time of the call. The
adapter should log either «reaction sent» or a specific error.

---

## 4. «Reactions on Mila's own messages don't fire»

**Symptom:** you (the operator) react to a message in the chat that Mila
herself posted, but nothing happens.

**Almost certainly:** this is expected. Telegram fires `message_reaction` for
the bot only when **someone else** reacts to a message. If you're testing by
manually reacting from another account or via a userbot, double-check you're
not signed in as the bot user.

If you really do get `chat_id == bot_id` reactions, the adapter usually
filters them out as `outgoing`. Look in the bridge handler — there may be a
`if (event.user.userId === botUserId) return;` guard. Remove if you genuinely
need self-reactions (rare).

---

## 5. «Operator puts 👍 and Mila still replies with text»

**Symptom:** the operator reacts 👍 «just to acknowledge». Mila reads the
reaction and sends a text message anyway — «Спасибо! Готова к следующей
задаче.» or similar. Defeats the whole purpose.

**Cause:** the `CLAUDE.local.md` for that group doesn't carry the
silence-as-response rule, or the model isn't reading it.

**Fix step 1:** verify the skill is actually loaded:

```bash
# inside the agent container
cat /workspace/group/CLAUDE.md | grep "acknowledge-reactions"
```

You should see the include directive. If not — `container.json` doesn't
have the skill enabled. Go to step 8 of `03-step-by-step.md`.

**Fix step 2:** confirm the instructions.md actually has the silence rule
(the language was added in commit `49b4ad2`):

```bash
grep -A2 "Молчание в ответ на 👍" container/skills/acknowledge-reactions/instructions.md
```

If your fork has an older instructions.md without that paragraph, replace it
with `templates/acknowledge-reactions-instructions.md.template`.

**Fix step 3:** if the skill IS loaded and DOES contain the rule, but Mila
still texts back — reinforce it in the per-group `CLAUDE.local.md`:

```markdown
## Silence-as-response (повтор)

Если в этом тике пришёл ТОЛЬКО `<reaction action="added">` (никакого
`<message>`), молчание — это правильный ответ для 👍 / ✅ / ❤️. Не пиши
текст. Не благодари. Просто ничего.
```

Some weeks of training data have biased models toward «every input deserves a
reply». A redundant per-group rule fixes it.

---

## Last resort — verify the source-of-truth commits

If something is off and you don't trust your applied patches, diff against
the originals:

```bash
git fetch https://github.com/<your-mila-mirror>/mila-nanoclaw
git show 259e3b9 -- src/channels/chat-sdk-bridge.ts src/channels/adapter.ts
git show 970f4ce -- container/agent-runner/src/formatter.ts
git show 49b4ad2 -- container/skills/acknowledge-reactions/instructions.md
```

These three commits ARE the entire feature. If your install matches them
line-for-line, the skill works. If anything diverges and you don't know why
— revert and re-apply the snippet from `templates/`.
