---
name: telegram-mv2
description: Reliably send richly-formatted Telegram messages via the @claude-plugins-official/telegram plugin's `mcp__plugin_telegram_telegram__reply` tool. The plugin does NOT auto-escape MarkdownV2 special characters — raw `**bold**`, `_italic_`, lists, tables, and links arrive in the chat as ugly literal text. This skill ships a PreToolUse hook that intercepts every reply call, runs the `text` through a markdown→MV2 converter, and sets `format: "markdownv2"`. Use when sending Telegram replies that contain ANY markdown formatting (bold, italic, code, lists, headings, links). Installation + the underlying rule are documented in this skill's README.
---

# telegram-mv2 — auto-convert markdown for the Telegram MCP plugin

## What this skill solves

The official [`telegram` Claude Code plugin](https://github.com/anthropics/claude-plugins-official) exposes a `reply` tool that accepts `parse_mode: "markdownv2"`. But it does NOT auto-escape — the caller is expected to pre-escape every reserved character per Telegram MV2 rules (`_ * [ ] ( ) ~ ` `> # + - = | { } . !`).

In practice agents forget. A message like:

```
**Сделано:**
- ✅ задача 1
- ✅ задача 2
```

lands in the chat as:

```
**Сделано:**
- ✅ задача 1
- ✅ задача 2
```

— literal asterisks, literal dashes, no formatting. Tables (with `|` pipes) come out worst — long ugly walls of `\|---\|---\|`.

## How this skill fixes it

A **PreToolUse hook** intercepts every `mcp__plugin_telegram_telegram__reply` call. If the `text` field contains markdown markers AND `format` is not already `"markdownv2"`, the hook:

1. Pipes the text through `nanoclaw/dist/channels/telegram-markdown-v2.js` (the converter that knows Telegram's escape rules).
2. **Blocks the call** with `permissionDecision: "deny"` and a `permissionDecisionReason` that contains the already-converted text.
3. Claude reads the reason, copy-pastes the converted text into a new call with `format: "markdownv2"`, and the message goes through cleanly.

> Why block instead of mutate? Claude Code's PreToolUse hook API does NOT currently support mutating tool inputs (verified May 2026 — `modifiedInput` does not propagate). Blocking with a precise reason is the next-best — it costs one round-trip but guarantees that no raw markdown ever reaches Telegram.

## Behavior

The hook is conservative — it only mutates when:
- Tool is exactly `mcp__plugin_telegram_telegram__reply`
- Text contains at least one markdown marker: `**bold**`, `__italic__`, bulleted/numbered lists, `# headings`, `` `code` ``, `[link](url)`, or `| pipe |`
- `format` is not already set to `"markdownv2"`

Otherwise it passes through silently (empty JSON output, zero overhead).

## Rules the agent must still follow

Even with the hook, two rules remain on the agent:

1. **No markdown tables.** Telegram MV2 has no table syntax. The converter just escapes the pipes, so tables render as `\| col \| col \|` walls. Use bulleted lists with bold labels instead:
   - ❌ `| Метрика | Значение |\n|---|---|\n| Cost | $0.23 |`
   - ✅ `**Cost** · $0.23` (one bullet per row)

2. **Don't write `_text_` in word-of-mouth Russian.** Telegram's MV2 italic syntax is `_text_` (single underscores), but Russian text often contains underscores in code identifiers like `python_module`. The converter escapes them, but it's safer to use code-span `` `python_module` `` for any identifier.

## Files

```
.claude/
├── hooks/telegram-mv2-pretool.ts   ← the hook script (executable bun)
├── settings.json                   ← registers the hook under PreToolUse
└── skills/telegram-mv2/
    ├── SKILL.md                    ← this file (agent-facing)
    └── README.md                   ← human-facing install guide for porting to other projects
```

## Verification

In any new session within this project, send a Telegram reply that contains `**bold**`. Check the `.claude/hooks/` script output via the Claude Code log — you should see the hook fire and the message arrive in Telegram with proper bold formatting.

If the hook is misbehaving (e.g. converter import fails), it falls back to pass-through — the message goes raw markdown but doesn't crash. Check `~/.claude/hook-stderr.log` (or wherever Claude Code logs hook errors) for diagnostic lines prefixed `[mv2-hook]`.

## Limits

- **Project-scoped.** This is a per-project hook (`.claude/settings.json` in the project root). To use it elsewhere, see `README.md` for porting steps.
- **Single converter path** — the hook hardcodes `/Users/amirai/nanoclaw/dist/channels/telegram-markdown-v2.js`. Other installs will need to point at their own copy of the converter (or vendor it into this skill).
- **No detection for double-conversion.** If the agent manually converts AND the hook converts, the result is double-escaped (literal `\*` etc.). Don't pre-convert when the hook is installed.
