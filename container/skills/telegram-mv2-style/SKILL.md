---
name: telegram-mv2-style
description: Стиль и оформление постов в Telegram. Хост сам отправляет структурный контент (таблицы, заголовки, списки, цитаты, сворачиваемые блоки) как нативные Telegram Rich Messages, а простой текст — через MarkdownV2. Пиши обычный GitHub-Markdown как есть, ничего вручную не эскейпь. Этот скилл — про то какие конструкции рендерятся, и как собрать сообщение чтобы читалось хорошо и на десктопе, и на мобильном.
---

# Telegram — оформление постов

**Пиши обычный GitHub-Flavored Markdown.** Хост сам выбирает путь доставки:

- Если в сообщении есть **структура** (таблица, заголовок, список, цитата, код, `<details>`, `**жирный**`, …) — оно уходит как **Telegram Rich Message** (`sendRichMessage`, новый формат от 11.06.2026): таблицы, заголовки, сворачиваемые блоки и выносные цитаты рендерятся **нативно**. Эскейпить ничего не надо, `snake_case` не превращается в курсив.
- Если это **простой текст** без разметки — уходит как обычное сообщение.
- Фолбэк на MarkdownV2 встроен на случай ошибки/старого клиента — о нём думать не нужно.

Логика: `src/channels/telegram-rich.ts` (`hasRichFeatures` → `sendRichOrFallback`) поверх старого `telegram-markdown-v2.ts`.

## What renders natively (Rich Markdown — GFM)

| You write | Renders as |
|-----------|------------|
| `# Heading … ###### H6` | **настоящий заголовок** (1 крупный … 6 мелкий) |
| `**bold**` / `*italic*` / `_italic_` | bold / italic |
| `__bold__` (GFM) / `~~strike~~` / `==marked==` | bold / strikethrough / выделение |
| `\|\|spoiler\|\|` | спойлер (tap to reveal) |
| `` `code` `` / ` ```python\n…\n``` ` | inline / блок кода с подсветкой |
| `[label](https://…)` | кликабельная ссылка |
| `- item` / `* item` / `1. item` | списки, **вложенность работает** |
| `- [ ] todo` / `- [x] done` | чек-листы |
| `\| A \| B \|` + `\|:--\|--:\|` | **нативная таблица** (выравнивание, до 20 колонок) |
| `> quote` | блок-цитата |
| `<aside>текст<cite>Автор</cite></aside>` | выносная цитата по центру |
| `<details open><summary>…</summary>…</details>` | **сворачиваемый блок** (внутри — любой markdown) |
| `текст[^1]` + `[^1]: …` | сноска |
| `$x^2$` / `$$E=mc^2$$` | формула (LaTeX) |
| `<u>` `<sub>` `<sup>` `<footer>` | подчёркнутый / индексы / подвал |
| `---` | разделитель |

**Используй таблицы для табличных данных** (сделки, метрики, сравнения), `<details>` для длинных приложений, `# заголовки` для структуры отчётов — теперь это рендерится красиво.

## What still does NOT work

- **Локальные картинки через `![](url)`** рендерятся только по HTTP(S)-URL, отдельным блоком. Для локального файла — прикрепляй через `send_file` (тогда сообщение уйдёт обычным путём с вложением, без rich-разметки).
- **Сверхдлинные сообщения** — лимит rich-тела 32768 символов / 500 блоков. Очень длинное разбивай.

## Composing a clear message

1. **Lead with the headline.** First line is what shows in the chat list preview. Make it count: a status, a result, or a question.
2. **Use bold for labels, not decoration.** `*Status:*` works. `*** important ***` doesn't.
3. **Bullets over prose for lists ≥ 3 items.** Three or more parallel things → list. One or two → inline.
4. **Code blocks for anything machine-readable** — paths, commands, IDs, JSON snippets, logs. The monospace font + horizontal scroll makes them legible on mobile.
5. **Blockquotes for citations.** Use `>` when echoing something the user said or quoting an external source.
6. **Headings are real now — use them for real structure.** `#`/`##` give native headings; good for sectioning a report or digest. Still don't over-segment a short message on mobile.
7. **Tabular data → a table.** Deals, metrics, comparisons, schedules render as a native table — far clearer than bullet soup. Keep columns ≤ 4-5 for mobile width.
8. **Long appendix / raw detail → `<details>`.** Keep the message scannable; tuck the long part behind a collapsible summary.
9. **Don't pile on emoji.** One contextual emoji at the start of a status line is plenty.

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
