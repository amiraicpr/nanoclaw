# Color & style mapping

How the optional `style` field on each option flows from agent to Telegram.

## Agent-facing values

`ask_user_question.options[].style` and `send_card.card.actions[].style` accept:

| value       | intent                              | emoji prefix to pair |
| ----------- | ----------------------------------- | -------------------- |
| `"success"` | Confirm / yes / create / send       | `✅`                  |
| `"danger"`  | Cancel / no / delete / destructive  | `❌` `🗑`             |
| `"primary"` | Main action, neutral primary choice | `✏️` `📤` `▶️`        |
| `"default"` | Secondary / skip / info / later     | `⏭` `ℹ️` `⏰`         |
| *(omitted)* | Same as `"default"`                  | (free)               |

## Chat SDK ButtonStyle

The Chat SDK (`chat@4.26.0`) exposes:

```ts
type ButtonStyle = "primary" | "danger" | "default";
```

There is no `"success"` here. The bridge (`src/channels/chat-sdk-bridge.ts`) maps:

- agent `"success"` → SDK `"primary"`
- agent `"primary"` → SDK `"primary"`
- agent `"danger"`  → SDK `"danger"`
- agent `"default"` → SDK `"default"`

The agent-supplied value is preserved verbatim in the persisted card metadata (`pending_questions`) — only the Button element gets the mapped value.

## Telegram (current behaviour)

`@chat-adapter/telegram@4.26.0` does **not** forward `style` to Telegram. Its `toInlineKeyboardRow` emits:

```js
{ text: convertLabel(action.label), callback_data: encodeTelegramCallbackData(action.id, action.value) }
```

Result: Telegram renders all callback buttons in the default grey style. **Colour intent reaches the user only through the emoji prefix on the label**, which is why the skill instructs «always emoji-prefix every button».

This is honest about today's state. When the adapter starts honouring `style` (or when an updated Bot API permits per-button colour), the rest of the pipeline already passes the field through — no code change needed in the skill.

## When in doubt

Pick the emoji first; pick the style second. If a channel renders style natively, the colour reinforces the emoji. If not, the emoji carries the meaning alone. Either way the user reads the intent in <300ms.

## Examples

```ts
// Confirm / cancel — classic green vs red
{ label: '✅ Создать', style: 'success' }
{ label: '❌ Отмена',  style: 'danger' }

// Main vs secondary — blue vs grey
{ label: '📤 Опубликовать', style: 'primary' }
{ label: '⏰ Позже',        /* no style */ }

// Three-way with one CTA
{ label: '✅ Согласовать',  style: 'success' }
{ label: '✏️ Править',      style: 'primary' }
{ label: '🗑 Отклонить',    style: 'danger'  }
```
