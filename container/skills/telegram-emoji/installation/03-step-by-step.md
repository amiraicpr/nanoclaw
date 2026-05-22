# 03 — Step by step

Run through these in order. Each step is small, idempotent, and easy to verify.
Pause at every "Verify" — if the check fails, fix before moving on.

---

## Step 1 — Confirm Bot API version + adapter

```bash
# Check the package version of your Telegram adapter
grep -E '"@chat-adapter/telegram"' package.json
grep -E '"@chat-sdk/core"' package.json

# Confirm the symbols this skill depends on exist
grep -r "processReaction" node_modules/@chat-adapter/telegram/dist/
grep -r "onReaction" node_modules/@chat-sdk/core/dist/
```

**Verify:** both `processReaction` (adapter) and `onReaction` (Chat SDK) should
appear. If either is missing — upgrade the package and re-run.

---

## Step 2 — Update `allowed_updates`

Find where your bot calls `bot.start(...)` or sets `allowed_updates`:

```bash
grep -rn "allowed_updates" src/ node_modules/@chat-adapter/telegram/dist/ | head
```

If the adapter owns it, you may need to override via a config option (check
the adapter's README). If you ship your own native Telegram adapter at
`src/channels/telegram.ts`, edit it directly:

```typescript
await this.bot.start({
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

See `templates/allowed-updates-config.json.example`.

**Verify:** after restart, send yourself a DM, react to it with 👍. Open the
host logs (`logs/nanoclaw.log` on Mila). Search for `onReaction` or
`reaction` — you should see the event arriving even before any other patches
are applied.

---

## Step 3 — Patch `src/channels/chat-sdk-bridge.ts`

Add an `onReaction` handler that forwards reactions as inbound messages.
Copy the contents of `templates/onReaction-handler.ts.snippet` and paste
into `chat-sdk-bridge.ts` immediately **after** the existing
`chat.onMessage(...)` handler and **before** `chat.onAction(...)`.

The snippet is taken verbatim from Mila's commit `259e3b9`.

**Verify:** `pnpm run build` succeeds. No new TypeScript errors.

---

## Step 4 — Widen `InboundMessage.kind` and `InboundEvent.message.kind`

In `src/channels/adapter.ts`:

```diff
 export interface InboundEvent {
   threadId: string | null;
   message: {
     id: string;
-    kind: 'chat' | 'chat-sdk';
+    kind: 'chat' | 'chat-sdk' | 'reaction';
     content: string;
     ...
   };
 }

 export interface InboundMessage {
   id: string;
-  kind: 'chat' | 'chat-sdk';
+  kind: 'chat' | 'chat-sdk' | 'reaction';
   content: unknown;
   ...
 }
```

If your fork has additional kinds (`'webhook'`, `'a2a'`, `'system'`, etc.),
just add `'reaction'` to the union — order doesn't matter.

**Verify:** `pnpm run build` still clean.

---

## Step 5 — Patch the container formatter

In `container/agent-runner/src/formatter.ts`, paste the function from
`templates/reaction-formatter.ts.snippet` (verbatim from commit `970f4ce`).
Also wire the filter + dispatch:

```diff
 export function formatMessages(messages: MessageInRow[]): string {
   const webhookMessages = messages.filter((m) => m.kind === 'webhook');
   const a2aMessages = messages.filter((m) => m.kind === 'a2a');
   const systemMessages = messages.filter((m) => m.kind === 'system');
+  const reactionMessages = messages.filter((m) => m.kind === 'reaction');

   const parts: string[] = [];
   ...
   if (systemMessages.length > 0) {
     parts.push(...systemMessages.map(formatSystemMessage));
   }
+  if (reactionMessages.length > 0) {
+    parts.push(...reactionMessages.map(formatReactionMessage));
+  }
   return header + parts.join('\n\n');
 }
```

**Verify:** `pnpm exec tsc -p container/agent-runner/tsconfig.json --noEmit`
runs clean. Then `bun test` inside `container/agent-runner/` — the
formatter tests pass.

---

## Step 6 — (Optional) Add formatter test fixtures

If your repo has `container/agent-runner/src/formatter.test.ts`, add a
fixture for `kind='reaction'`. Commit `970f4ce` shipped 30 lines of tests —
crib them. Otherwise skip.

---

## Step 7 — Install the `acknowledge-reactions` skill

```bash
mkdir -p container/skills/acknowledge-reactions
cp templates/acknowledge-reactions-instructions.md.template \
   container/skills/acknowledge-reactions/instructions.md
```

Then create `container/skills/acknowledge-reactions/SKILL.md`:

```markdown
---
name: acknowledge-reactions
description: React with 👀 (or similar) the moment a user message arrives — visual ACK that you've started processing. Plus understand inbound emoji reactions as user feedback signals.
---

# Acknowledge reactions

Ships an `instructions.md` fragment teaching the agent to:

1. React with 👀 to incoming user messages immediately on receipt.
2. Treat inbound emoji reactions as compact user feedback (👍 = ok, ❌ = stop, ❤️ = great, etc.).

Auto-included in every group's CLAUDE.md once this folder exists.
```

**Verify:** `ls container/skills/acknowledge-reactions/` shows both
`instructions.md` and `SKILL.md`.

---

## Step 8 — Enable in target groups

For each agent group where you want auto-👀, edit the group's `container.json`
and add `"acknowledge-reactions"` to the `skills` array:

```json
{
  "image": "nanoclaw-agent:latest",
  "skills": [
    "welcome",
    "self-customize",
    "acknowledge-reactions"
  ],
  "memory": "..."
}
```

If your fork has moved skill enablement to the central DB
(`agent_groups.skills` column or similar), enable it there instead.

**Verify:** spawn the container for that group and run, inside it:

```bash
cat /workspace/group/CLAUDE.md | grep -A3 "acknowledge-reactions"
```

You should see the auto-included instructions fragment.

---

## Step 9 — (Optional) Add per-group emoji vocabulary

Per-group customisations go in the agent's `CLAUDE.local.md` (in the group's
workspace, `groups/<folder>/workspace/`). You can copy the contents of
`examples/reaction-vocabulary.md` directly, or write a project-specific
one.

The default vocabulary in the skill is enough for most groups — skip this
step if you don't have a specific reason to override.

---

## Step 10 — Rebuild + restart

```bash
./container/build.sh
launchctl kickstart -k gui/$(id -u)/com.nanoclaw       # macOS
# systemctl --user restart nanoclaw                    # Linux
```

**Verify end-to-end:**

1. Send a text message to your bot in Telegram.
2. Within ~2 seconds — 👀 appears on your message. (Outbound flow works.)
3. Wait for Mila's reply, long-press it, react with 👍.
4. Check `logs/nanoclaw.log` for the inbound `onReaction` event.
5. Check the next session log inside the container — Mila should see a
   `<reaction sender="..." emoji="👍" action="added" />` tag.
6. **Mila should NOT reply with text** to the 👍. Silence-as-response is
   correct behaviour.
7. Send another message. Long-press Mila's reply and react with ❌.
8. Mila should now reply: «принято, не продолжаю» (or similar) and ask what
   you want instead.

If all six checkpoints pass — you're done. If any fail, see
[04-troubleshooting.md](04-troubleshooting.md).

---

Next: [04-troubleshooting.md](04-troubleshooting.md).
