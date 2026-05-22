# Troubleshooting

## «Кнопки не появляются»

Symptoms: agent replies with text «1️⃣ Да 2️⃣ Нет» or «Создать или отменить?» without any tappable buttons.

Causes:

1. **Skill not loaded in the group.** Check `groups/<group>/container.json` — `"inline-buttons"` must be in `skills`. Restart the container after editing.
2. **CLAUDE.local.md contradicts the rule.** If the file still says «inline-варианты `1️⃣ 2️⃣ 3️⃣` по 3–7 слов» as a positive template, the agent will treat that as guidance and skip `ask_user_question`. Replace with the explicit rule from `installation/03-step-by-step.md`.
3. **Agent treated the question as «open answer».** If the prompt is genuinely a free-form ask («что напишем дальше?»), buttons aren't right. But if there are 2–4 concrete options, the agent should pick `ask_user_question` — call it out in the next message: «это был выбор, дай кнопки».

## «Tap кнопки не вызывает callback»

Symptoms: button visible, user taps, nothing happens. Loading spinner times out.

Causes:

1. **Callback payload too large.** Telegram caps `callback_data` at 64 bytes. The bridge encodes `ncq:<questionId>:<idx>` to stay under the cap; if you bypassed the bridge and passed a long `value` as the `id`, the adapter's `encodeTelegramCallbackData` will throw. Stick to `ask_user_question` (it uses the safe encoding).
2. **`actionId` prefix didn't match `ncq:`.** `chat-sdk-bridge.ts:333` only dispatches to `setupConfig.onAction` for `ncq:`-prefixed ids. Approval cards use `next:` and have their own path.
3. **Question id stale.** If the host restarted between card render and tap, `getAskQuestionRender(questionId)` returns undefined and the bridge falls back to `event.value`. The agent still gets a value, just without rich `selectedLabel` rewrite.

## «Цвет кнопки не отображается»

Symptoms: `style: "success"` set, button is still grey in Telegram.

Cause: `@chat-adapter/telegram@4.26.0` does not forward `style` into the Telegram inline_keyboard payload. Its `toInlineKeyboardRow` emits only `{text, callback_data}`. Until a newer adapter ships, Telegram renders all callback buttons as default grey.

Workaround: always include a colour-coded emoji prefix in `label` (✅ ❌ ✍️ 💬). The intent comes through visually regardless.

## «Карточка осталась с кнопками после нажатия»

Symptoms: tap succeeded, agent received the value, but the original message still shows buttons (so a second tap is possible).

Cause: `chat.onAction` calls `adapter.editMessage` to replace the card body with `selectedLabel` and remove the keyboard. If editMessage fails (e.g. message is too old, parse_mode mismatch), the warning «Failed to update card after action» logs but the callback dispatch still succeeds.

Fix: always set `selectedLabel` to something distinct from `label` (e.g. `"✅ Подтверждено"`), so a successful edit is visually obvious. If edits keep failing, check `logs/nanoclaw.log` for the adapter error.

## «Mila пишет текст 1️⃣2️⃣3️⃣ и одновременно отправляет ask_user_question»

This is fine — the skill explicitly allows the «✋ Что дальше? 1️⃣2️⃣3️⃣4️⃣» template **as long as** the same options are sent as buttons in parallel. The text version helps mobile users skim; the buttons keep the tap path open.

The bug is text-only: «✋ Что дальше? 1️⃣2️⃣3️⃣4️⃣» **without** an accompanying `ask_user_question` or `send_card`.

## «`ask_user_question` timed out»

Default timeout: 300 seconds. If the user takes longer (or never taps), the tool returns an error and the agent's turn ends with no decision.

Options:

1. Pass `timeout: 1800` (30 min) for slower decisions.
2. Use `send_card` instead — fire-and-forget; the agent moves on and listens for the eventual tap as a normal inbound. Trade-off: no turn pause, agent must be prepared to interleave the callback into ongoing work.

## «Agent skipped buttons because it «knew the answer»»

Symptoms: agent autonomously made the choice and reported «я сделала X» instead of asking.

If the choice was reversible and low-risk, this is sometimes the right call. If it wasn't — reinforce: «решения с последствиями (публикация, удаление, отправка) **всегда** через кнопки, даже если ты уверена». Add to the group's CLAUDE.local.md.
