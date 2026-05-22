# Step-by-step installation

Two file edits, one container rebuild. ~15 min total.

## Step 1 — Telegram adapter: capture the `quote` field

File: `src/channels/telegram.ts`

Find the existing `extractReplyContext` function. It probably already reads
`raw.reply_to_message`. Add the `quote.text` line:

```ts
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function extractReplyContext(raw: Record<string, any>): ReplyContext | null {
  if (!raw.reply_to_message) return null;
  const reply = raw.reply_to_message;
  // Bot API 7.0+: when user selected a fragment before replying,
  // raw.quote.text carries the selected text.
  const quoteText: string | null = typeof raw.quote?.text === 'string' ? raw.quote.text : null;
  return {
    text: reply.text || reply.caption || '',
    sender: reply.from?.first_name || reply.from?.username || 'Unknown',
    quote: quoteText,
  };
}
```

If your `ReplyContext` interface (in `src/channels/chat-sdk-bridge.ts`) doesn't
yet include `quote?: string | null`, add it:

```ts
export interface ReplyContext {
  text: string;
  sender: string;
  /** Telegram-style highlighted snippet (Bot API 7.0+). Null if user replied
   *  to whole message without selection. */
  quote?: string | null;
}
```

## Step 2 — Formatter: render quote when present

File: `container/agent-runner/src/formatter.ts`

Find the existing `formatReplyContext` function. Replace its body with:

```ts
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function formatReplyContext(replyTo: any): string {
  if (!replyTo) return '';
  const sender = replyTo.sender;
  if (!sender) return '';
  const quote = typeof replyTo.quote === 'string' ? replyTo.quote.trim() : '';
  if (quote) {
    return `\n  <quoted_message from="${escapeXml(sender)}" type="selected">${escapeXml(quote)}</quoted_message>\n`;
  }
  const text = replyTo.text;
  if (!text) return '';
  return `\n  <quoted_message from="${escapeXml(sender)}">${escapeXml(text)}</quoted_message>\n`;
}
```

The key shift: check `quote` first, render it with `type="selected"` if
present. Fall back to `text` otherwise. No behavior change for plain replies.

## Step 3 — Typecheck

```bash
NODE_OPTIONS="" pnpm exec tsc -p container/agent-runner/tsconfig.json --noEmit
```

Should be clean. If the host project has its own `tsc` step, run that too:

```bash
NODE_OPTIONS="" pnpm run build
```

## Step 4 — Tests

```bash
cd container/agent-runner && bun test src/formatter.test.ts
```

The existing formatter tests don't cover the quote field (it's a new branch)
but they validate the unchanged code paths. All should still pass.

Optionally add a new test case in `formatter.test.ts`:

```ts
test('formatReplyContext renders quote as type=selected when present', () => {
  const result = formatSingleChat({
    replyTo: { sender: 'Шахруз', text: 'long original message', quote: 'highlighted fragment' },
    text: 'reply text',
    // ... other required fields
  });
  expect(result).toContain('<quoted_message from="Шахруз" type="selected">highlighted fragment</quoted_message>');
  expect(result).not.toContain('long original message');
});
```

## Step 5 — Container rebuild

Formatter lives inside the container image. Bring everything down, rebuild,
bring back up.

```bash
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.nanoclaw.plist
# Wait for v3 containers to drain
for c in $(container list | grep nanoclaw-v3 | awk '{print $1}'); do
  container stop "$c" &
done
wait
bash container/build.sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.nanoclaw.plist
```

Tail the log for ~30s to verify clean boot:

```bash
tail -f logs/nanoclaw.log
```

## Step 6 — Smoke test

1. From your Telegram client, send the agent any reasonably long message
   ("write me 10 ideas for X").
2. When the agent replies, long-press one sentence in its reply, choose
   "Reply".
3. Telegram shows the selected fragment quoted above your message input.
4. Type your follow-up question and send.
5. Watch the agent's response — it should engage with the *specific
   fragment*, not the whole previous message.

To verify at the DB level:

```bash
sqlite3 <inbound.db> "SELECT content FROM messages_in ORDER BY timestamp DESC LIMIT 1" \
  | python3 -m json.tool | grep -A2 replyTo
```

You should see `"quote": "the fragment you selected"` on the inbound row.
