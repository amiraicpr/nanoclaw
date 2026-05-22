# Prerequisites

What the install assumes is already in place.

## Runtime

- **nanoclaw v2** (post-`migrate/v1-to-v2`) with the v3 group-container model. The agent-runner inside the container exposes `ask_user_question` and `send_card` as MCP tools out of the box; see `container/agent-runner/src/mcp-tools/interactive.ts`.
- **Bun**-based agent-runner (host runs Node). Two-DB session model is the IO surface — buttons travel as a chat-sdk card in `messages_out`, callback presses come back as `question_response` rows in `messages_in`.

## Channel

- The skill targets **Telegram** primarily, via the vendored `@chat-adapter/telegram` package (currently `4.26.0`) on top of `chat@4.26.0`.
- Other Chat SDK channels (Slack, Discord, Teams) inherit the same Card → Button pipeline; whether buttons render and how style is honoured depends on the adapter.
- Native button colours: the Chat SDK's `ButtonStyle` enum (`primary | danger | default`) is wired through to `Button({ style })`. The `@chat-adapter/telegram@4.26.0` adapter does **not** yet forward `style` into the Telegram payload — it only emits `{text, callback_data}`. Until a newer adapter ships, the emoji prefix on the label carries colour intent. Skill is forward-compatible: when the adapter starts honouring `style`, no agent-side changes are needed.

## MCP tools

Already wired in stock nanoclaw v2 — no copy step required:

- `mcp__nanoclaw__ask_user_question` (blocking, returns selected value)
- `mcp__nanoclaw__send_card` (fire-and-forget structural card with optional actions)

Source: `container/agent-runner/src/mcp-tools/interactive.ts` + `container/agent-runner/src/mcp-tools/interactive.instructions.md`.

## Telegram callback path

- `src/channels/chat-sdk-bridge.ts` builds `Card({ children: [CardText, Actions([Button…])] })` and posts via the adapter.
- The adapter encodes callback payload as `ncq:<questionId>:<idx>` (≤ 64 bytes — Telegram's hard cap).
- On tap, `chat.onAction` (`chat-sdk-bridge.ts` ~line 322) edits the card to show the `selectedLabel`, removes buttons, and dispatches `setupConfig.onAction(questionId, selectedValue, userId)` back to the agent-runner waiting in `ask_user_question`.

## Group config

To enable button-first behaviour for an agent group, the skill must be listed in `groups/<group>/container.json` under `skills`. Ten Mila groups already have it (per task #59 rollout):

```
telegram_main, telegram_inbox, telegram_octo, telegram_youtube,
telegram_instagram, telegram_ashotai-experts, telegram_channel-promoter,
telegram_client-profiler, telegram_partner-recruitment, _uzbek-tutor
```
