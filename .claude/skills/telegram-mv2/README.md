# telegram-mv2 — installation guide

A drop-in Claude Code skill that auto-converts markdown to Telegram MarkdownV2 for the `@claude-plugins-official/telegram` plugin. Prevents the recurring failure where agents send `**bold**` and get literal asterisks in the chat.

## What's in the box

- `SKILL.md` — agent-facing description of the rule + behavior
- `README.md` — this file
- `../../hooks/telegram-mv2-pretool.ts` — the PreToolUse hook script (bun)
- `../../settings.json` — registers the hook

## Installation in a new project

### 1. Prerequisites

You need a markdown→Telegram-MV2 converter. Two options:

**A. Use nanoclaw's converter** (if you have nanoclaw installed):
  - It's at `/Users/<you>/nanoclaw/dist/channels/telegram-markdown-v2.js`
  - Built from `src/channels/telegram-markdown-v2.ts` — run `pnpm run build` in nanoclaw if dist is missing

**B. Vendor a converter** if you don't have nanoclaw:
  - Copy the converter source from nanoclaw or write your own
  - Common public packages: `telegramify-markdown`, `telegram-format` (Node)
  - Update the `CONVERTER_PATH` constant in the hook script to point at your version

You also need `bun` (or adapt the hook to Node / Python — it just reads JSON from stdin and writes JSON to stdout).

### 2. Copy the files

```bash
cd /your/project/root
mkdir -p .claude/hooks .claude/skills/telegram-mv2
cp /path/to/nanoclaw/.claude/hooks/telegram-mv2-pretool.ts .claude/hooks/
cp /path/to/nanoclaw/.claude/skills/telegram-mv2/SKILL.md .claude/skills/telegram-mv2/
cp /path/to/nanoclaw/.claude/skills/telegram-mv2/README.md .claude/skills/telegram-mv2/
chmod +x .claude/hooks/telegram-mv2-pretool.ts
```

### 3. Update the hook to point at your converter

Edit `.claude/hooks/telegram-mv2-pretool.ts`, change:

```ts
const CONVERTER_PATH = "/Users/amirai/nanoclaw/dist/channels/telegram-markdown-v2.js";
```

to your converter's path.

### 4. Register the hook in `.claude/settings.json`

Add this to your project's `.claude/settings.json` (merge with existing settings):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "mcp__plugin_telegram_telegram__reply",
        "hooks": [
          {
            "type": "command",
            "command": ".claude/hooks/telegram-mv2-pretool.ts",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

Use an absolute path or a path relative to the project root, depending on your Claude Code version's hook resolution.

### 5. Verify

In a new Claude Code session in this project, ask Claude to send a Telegram reply containing `**bold text**`. Open Telegram — the word should appear bold, not as literal `**bold text**`.

Smoke test the hook standalone:

```bash
echo '{"hook_event_name":"PreToolUse","tool_name":"mcp__plugin_telegram_telegram__reply","tool_input":{"chat_id":"123","text":"hello **world**"}}' \
  | .claude/hooks/telegram-mv2-pretool.ts
```

Expected output (one line, JSON):

```json
{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow","modifiedInput":{"text":"hello *world*","format":"markdownv2"},"additionalContext":"..."}}
```

The `**world**` → `*world*` conversion is correct: Telegram MV2 uses single asterisks for bold.

## How it works

Claude Code's PreToolUse hook reads JSON on stdin (`tool_name` + `tool_input`) and writes JSON on stdout. Per the official spec it can allow / deny / ask / defer the call and attach a `permissionDecisionReason` — but **it cannot mutate tool inputs** (verified May 2026; earlier guidance to the contrary was wrong).

So this hook works by **blocking** raw-markdown calls. When the hook detects markdown markers in `text` and `format` is not `"markdownv2"`:

1. Runs the text through the converter.
2. Emits `permissionDecision: "deny"` with `permissionDecisionReason` that contains the already-converted text + a one-liner showing how to convert future calls.
3. Claude reads the deny reason, copy-pastes the converted text into a new call with `format: "markdownv2"`, and that call passes through clean.

One extra round-trip per "I forgot to convert" call. In exchange: zero raw markdown ever reaches Telegram.

The hook passes through silently (empty `{}`) when:
- Tool is not the Telegram reply tool
- `format` is already `"markdownv2"`
- Text has no markdown markers (plain text)

Common-case overhead is one Bun startup (~30 ms). Hook spec: https://docs.claude.com/en/docs/claude-code/hooks

## Constraints

- **Don't pre-convert manually if the hook is installed.** Doing both = double-escaped `\*` literals. Just write natural markdown.
- **Markdown tables won't render.** Telegram MV2 has no table syntax. The hook just escapes pipes. Use bulleted lists with bold labels instead.
- **The hook is project-scoped.** Add it to each project's `.claude/settings.json`. Or move to `~/.claude/settings.json` for user-wide application.

## Sharing the skill

To distribute this skill to other agents or other developers:

1. Zip up `.claude/hooks/telegram-mv2-pretool.ts` + `.claude/skills/telegram-mv2/` + the settings snippet.
2. Send with a one-liner: "drop these into your project's `.claude/`, add the hooks block to your settings.json, point CONVERTER_PATH at your markdown converter, done."

That's it. No dependencies beyond `bun` and a converter.
