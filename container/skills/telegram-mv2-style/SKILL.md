---
name: telegram-mv2-style
description: Стиль и оформление постов в Telegram через MarkdownV2. Хост сам конвертит твой обычный CommonMark в MV2 — пиши Markdown как есть, ничего вручную не эскейпь. Этот скилл — про то какие конструкции рендерятся нативно, какие нет, и как собрать сообщение чтобы читалось хорошо и на десктопе, и на мобильном.
---

# Telegram MV2 — оформление постов

The host runs your reply through `markdownToTelegramV2` (`src/channels/telegram-markdown-v2.ts`) and ships it with `parse_mode=MarkdownV2`. **You write normal Markdown** — the converter escapes punctuation, downgrades `**bold**` to `*bold*`, turns `## Title` into a bold line, etc. Don't pre-escape anything yourself; you'd double-escape.

## What renders natively

| You write | Renders as |
|-----------|------------|
| `**bold**` | **bold** |
| `*italic*` or `_italic_` | _italic_ |
| `__underline__` | underline |
| `~~strikethrough~~` | strikethrough |
| `||spoiler||` | spoiler (tap to reveal) |
| `` `inline code` `` | `inline code` |
| ` ```python\n…\n``` ` | fenced code block, with syntax highlighting |
| `[label](https://…)` | clickable link |
| `## Heading` (any level) | bold line (no native heading in Telegram) |
| `- item` / `* item` | `• item` |
| `1. item` | `1. item` (the dot is auto-escaped) |
| `> quoted line` | blockquote |
| `---` (horizontal rule) | dropped |

## What does NOT work

- **Tables** — Telegram has no table support. Use a fenced code block for monospace alignment, or restructure as a bulleted list with `*Label:*` prefixes.
- **Nested lists** — Telegram doesn't indent. Each line renders as flat `• text`. Either flatten or use sub-bullets like `  ◦ sub`.
- **Images via markdown** (`![alt](url)`) — won't render. Attach files via the message infrastructure if you need an image.
- **HTML** — we're on MarkdownV2, not HTML mode. Don't use `<b>`, `<i>`, etc.

## Composing a clear message

1. **Lead with the headline.** First line is what shows in the chat list preview. Make it count: a status, a result, or a question.
2. **Use bold for labels, not decoration.** `*Status:*` works. `*** important ***` doesn't.
3. **Bullets over prose for lists ≥ 3 items.** Three or more parallel things → list. One or two → inline.
4. **Code blocks for anything machine-readable** — paths, commands, IDs, JSON snippets, logs. The monospace font + horizontal scroll makes them legible on mobile.
5. **Blockquotes for citations.** Use `>` when echoing something the user said or quoting an external source.
6. **No headings just for structure.** A single `##` to title a long message is fine; multiple headings clutter on mobile. Bold lines work better as section dividers.
7. **Don't pile on emoji.** One contextual emoji at the start of a status line is plenty.

## Examples

### Good — status update

```
✅ *Plane integration deployed*

- API key wired through OneCLI
- Webhook endpoint live at `/plane/webhook`
- 3 test issues created and synced

Next: wire Cloudflare Tunnel monitoring.
```

### Good — code with context

```
The bug is in `container-runner.ts:301`. The `exec` form preserves signals:

` ``ts
exec(`bun run /app/src/index.ts`)
`` `

Don't reintroduce a `tsc` build step — image has no `/app/dist`.
```

### Good — quoting the user

```
> ты можешь подключиться через api - plane_api_476a7ada…

Yes — connected. Token saved to `~/nanoclaw/plane-mcp/.env`. 8 tools exposed on port 10260.
```

### Bad — too many headings on mobile

```
## Overview
## Approach
## Steps
### Step 1
### Step 2
## Conclusion
```

Compress into one `*Heading*` + bullets.

## Tricky escape cases (the converter handles these — just be aware)

These all go through fine without you doing anything special:

- Dates: `2026-05-22` (dashes auto-escaped)
- Sentences with `!`, `.`, `?` (auto-escaped)
- Parentheses around asides: `(see docs)` → `\(see docs\)` (auto)
- File paths: `~/nanoclaw/src/index.ts` (the dots auto-escape)
- URLs inside `[…](…)`: the URL part is preserved as-is

If something renders weirdly, it's almost always because of an unbalanced `*` or `_` in your output (the tokenizer thinks it's an open marker with no close). Check your asterisks pair up.
