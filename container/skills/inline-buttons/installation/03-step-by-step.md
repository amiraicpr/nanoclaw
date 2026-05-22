# Step by step

How to enable the inline-buttons skill for a new agent group.

## 1. Confirm tooling

Stock nanoclaw v2 already ships:

- `ask_user_question` and `send_card` MCP tools (`container/agent-runner/src/mcp-tools/interactive.ts`)
- Chat SDK Card → Telegram InlineKeyboard rendering (`src/channels/chat-sdk-bridge.ts`, search for `'ask_question'`)
- Callback resolution via `chat.onAction` (same file, search for `actionId.startsWith('ncq:')`)

If any of those is missing, you're on a pre-v2 install — run `/migrate-v1-to-v2` first.

## 2. Verify Telegram adapter version

```bash
cat node_modules/@chat-adapter/telegram/package.json | grep version
```

- Any 4.x version renders the buttons themselves.
- Native button colour (per a hypothetical Bot API 9.4) requires the adapter to forward the `style` field into the Telegram payload. As of `@chat-adapter/telegram@4.26.0` it does not — colour intent is communicated through the emoji prefix on the button label. The skill code is forward-compatible.

## 3. Add the skill to the group

Edit `groups/<group>/container.json` and add `"inline-buttons"` to the `skills` array:

```jsonc
{
  // …
  "skills": [
    "core",
    "interactive",
    "inline-buttons"
  ]
}
```

On next container start the agent-runner mounts `container/skills/inline-buttons/` into the system prompt path.

## 4. Reinforce the rule in the group's CLAUDE.local.md

The skill says «buttons are the default when there is a choice». For groups that previously used a text-only «✋ Что дальше? 1️⃣2️⃣3️⃣» template, add one explicit line at the top of `groups/<group>/CLAUDE.local.md`:

```md
Когда ответ подразумевает выбор — всегда `ask_user_question` или `send_card`, не текст с 1️⃣2️⃣3️⃣. Текст-список без кнопок = диалоговый тупик.
```

That line overrides any older «inline-варианты 1️⃣ 2️⃣» phrasing the file may still contain. Better still: search and replace antipattern templates as you migrate each group.

## 5. Smoke-test in the group's Telegram chat

Ask the agent something with a clear two-option choice, e.g.:

> «Опубликовать сейчас или завтра утром?»

Expected:

1. Agent calls `ask_user_question` and posts a card with two tappable buttons.
2. You tap one → the card text updates to show your `selectedLabel`.
3. Buttons disappear, agent continues its turn with the selected value.

If you instead see plain text «1️⃣ Сейчас 2️⃣ Завтра» — the skill is loaded but the rule isn't landing. Check that `container/skills/inline-buttons/instructions.md` is mounted (look for it in the container's `/workspace/skills` listing) and that the group's CLAUDE.local.md doesn't override the rule with an older template.

## 6. (Optional) Roll the antipattern cleanup across all groups

The audit (see SKILL.md history) identified `1️⃣2️⃣3️⃣` text-menu templates in:

- `groups/telegram_main/CLAUDE.local.md` (lines ~205, ~373, ~427)
- `groups/telegram_youtube/CLAUDE.local.md` (lines ~60, ~167)
- `groups/telegram_octo/CLAUDE.local.md` (lines ~163, ~286, ~184)
- and a few more

Plan a follow-up pass to rewrite those to «`ask_user_question` с N кнопками» so the skill rule isn't being contradicted by the per-group memory.
