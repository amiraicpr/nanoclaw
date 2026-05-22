# Architecture

## Data flow (happy path)

```
agent (container)                host (Node)                      Telegram
   │                                │                                │
   │ ask_user_question({           │                                │
   │   title, question,             │                                │
   │   options:[{label,style,…}]   │                                │
   │ })                             │                                │
   │── writes messages_out row ───▶│                                │
   │   kind=chat-sdk                │                                │
   │   content={type:ask_question,  │                                │
   │     questionId, options[]}     │                                │
   │                                │ delivery.ts polls outbound.db  │
   │                                │ chat-sdk-bridge.deliver()      │
   │                                │   builds Card({                │
   │                                │     children:[CardText,        │
   │                                │       Actions([Button({        │
   │                                │         id:`ncq:<id>:<idx>`,   │
   │                                │         label, value, style    │
   │                                │       })])]                    │
   │                                │   })                           │
   │                                │── adapter.postMessage ───────▶│
   │                                │                                │ renders
   │                                │                                │ InlineKeyboardMarkup
   │                                │                                │
   │                                │                                │ user taps button
   │                                │◀── callback_query ─────────────│
   │                                │ chat.onAction(event)           │
   │                                │   parses `ncq:<id>:<idx>`      │
   │                                │   resolves idx → option.value  │
   │                                │   edits card (selectedLabel)   │
   │                                │   setupConfig.onAction(…)      │
   │                                │── writes messages_in row ─────▶│
   │◀── poll inbound.db ────────────│   kind=system,                  │
   │   findQuestionResponseOn       │   content={type:question_       │
   │   returns selectedOption       │     response, selectedOption}   │
   │                                │                                │
   │ ask_user_question returns      │                                │
   │ → agent continues turn         │                                │
```

## Primitives

### Card (chat-sdk)

```ts
Card({
  title: string,
  children: [
    CardText(question),
    Actions([
      Button({ id, label, value, style? }),
      …
    ]),
  ],
})
```

- `id` — used for callback routing (`ncq:<questionId>:<idx>`).
- `label` — what the user sees on the button; **always** prefix an emoji (✅ ❌ ✍️ 💬 ⏭ 🗑 ℹ️).
- `value` — what the agent receives back as the selected option's value.
- `style` — `"primary" | "danger" | "default"` per Chat SDK `ButtonStyle`. The agent-runner additionally accepts `"success"` as a synonym for `"primary"` (auto-mapped in `chat-sdk-bridge.ts`).

### Telegram InlineKeyboard

`@chat-adapter/telegram@4.26.0` converts `Actions` rows into Telegram `inline_keyboard` rows:

```ts
// node_modules/@chat-adapter/telegram/dist/index.js
function toInlineKeyboardRow(actions) {
  return actions.children.map(a => ({
    text: convertLabel(a.label),
    callback_data: encodeTelegramCallbackData(a.id, a.value),
  }));
}
```

Callback payload format: `chat:{"a":"ncq:<qid>:<idx>","v":"<value>"}` capped at 64 bytes. If the agent's `value` is long, the encode step throws and the message is dropped — that's why the bridge encodes `idx` into the `id` (1–2 bytes) instead of relying on `value`.

**Style is currently dropped at this stage.** The Chat SDK's `ButtonElement.style` is set on the in-memory tree, but the adapter's `toInlineKeyboardRow` doesn't read it. Telegram thus renders default-grey buttons regardless. Forward-compat: when the adapter starts emitting `style`, the agent code already passes it through, so no skill changes are needed.

### Callback resolution

- `callback_query` lands at `chat.onAction` in `chat-sdk-bridge.ts` (line ~322).
- Bridge parses `parts = event.actionId.split(':')` and pulls `questionId = parts[1]`, `idx = parts[2]`.
- `getAskQuestionRender(questionId)` looks up the persisted card metadata so we can grab the option's `selectedLabel` and rewrite the message body to confirm the choice.
- `setupConfig.onAction(questionId, selectedOption, userId)` lands the response back in the agent-runner's inbound.db, unblocking the polling `ask_user_question` handler.

## Why callback_data is indexed, not raw value

Telegram's 64-byte limit deadlocked sessions when long `value` strings (`"create-task-in-project-onboarding-day-3"`) overflowed encoded JSON. The fix (in trunk): the bridge encodes a stable per-question index and resolves it back to the agent-supplied `value` via the persisted `pending_questions` row. Don't change this encoding without reading the wiki entry on the 64-byte deadlock.
