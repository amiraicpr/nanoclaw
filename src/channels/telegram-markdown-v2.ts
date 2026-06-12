/**
 * Convert Claude's CommonMark output to Telegram MarkdownV2.
 *
 * Why: Telegram's legacy `Markdown` (v1) supports only *bold*, _italic_,
 * `code`, ```fences```, and [text](url). No underline, strikethrough,
 * spoilers, blockquotes, headings, expandable quotes, custom emoji. Also
 * v1 is permissive about unescaped punctuation, which is why our previous
 * pipeline could get away with just sanitizing.
 *
 * MarkdownV2 supports the full surface (underline `__u__`, strike `~s~`,
 * spoiler `||x||`, blockquote `>`, expandable `**>...||`, headings via
 * bold). But it is STRICT: every one of `_ * [ ] ( ) ~ \` > # + - = | { }
 * . !` must be backslash-escaped wherever it appears outside formatting
 * markers, or Telegram returns 400 and the message is dropped.
 *
 * Strategy: tokenize the input by formatting marker, transform markers
 * for v2, escape punctuation only inside non-formatting text segments.
 * Heading lines (`## Title`) become `*Title*`. Lists (`- item`) become
 * `• item`. Horizontal rules are dropped. Code spans/fences pass through
 * untouched (Telegram doesn't reinterpret their content).
 *
 * This converter is deliberately conservative: when in doubt it errs
 * toward "show the literal character" rather than "interpret as
 * formatting", because a 400 on send is worse than a slightly less
 * rendered message.
 */

const MV2_SPECIAL_CHARS = /[_*[\]()~`>#+\-=|{}.!\\]/g;

/**
 * Escape every MarkdownV2 special character in plain text. Use only for
 * segments that should render literally — never call this on text that
 * is already inside a formatting marker, or you'll double-escape.
 */
export function escapeMarkdownV2(text: string): string {
  return text.replace(MV2_SPECIAL_CHARS, '\\$&');
}

/**
 * Escape only the characters Telegram still reinterprets *inside*
 * formatting markers: `\` and the marker character itself for the
 * closing delimiter. Per Telegram docs, inside bold/italic/underline/
 * strikethrough/spoiler we still must escape `\` and the surrounding
 * marker. We escape conservatively: backslash plus the universal set,
 * since putting an extra backslash before a non-special char is
 * harmless ("\a" renders as "a" in MV2).
 *
 * In practice this is the same routine as escapeMarkdownV2 — Telegram
 * tolerates the over-escape and we get a uniform rule.
 */
export function escapeInsideFormat(text: string): string {
  return text.replace(MV2_SPECIAL_CHARS, '\\$&');
}

interface Token {
  kind:
    | 'text'
    | 'code-inline'
    | 'code-fence'
    | 'bold'
    | 'italic'
    | 'underline'
    | 'strike'
    | 'spoiler'
    | 'link'
    | 'newline';
  raw: string;
  // For bold/italic/etc. — the inner content, still raw markdown
  content?: string;
  // For link
  url?: string;
  // For code-fence — optional language
  lang?: string;
}

/**
 * Tokenize a single line of (already-line-split) markdown into formatting
 * runs. Code spans and fenced blocks are handled at the outer
 * `markdownToTelegramV2` level, not here — by the time we get here, the
 * line is guaranteed code-free.
 */
function tokenizeLine(line: string): Token[] {
  const tokens: Token[] = [];
  let i = 0;
  const n = line.length;

  while (i < n) {
    const c = line[i];
    const c2 = line.slice(i, i + 2);

    // Bold: **text**
    if (c2 === '**') {
      const close = line.indexOf('**', i + 2);
      if (close !== -1) {
        tokens.push({ kind: 'bold', raw: line.slice(i, close + 2), content: line.slice(i + 2, close) });
        i = close + 2;
        continue;
      }
    }

    // Underline: __text__
    if (c2 === '__') {
      const close = line.indexOf('__', i + 2);
      if (close !== -1) {
        tokens.push({ kind: 'underline', raw: line.slice(i, close + 2), content: line.slice(i + 2, close) });
        i = close + 2;
        continue;
      }
    }

    // Strikethrough: ~~text~~ (CommonMark) or ~text~ (also accept)
    if (c2 === '~~') {
      const close = line.indexOf('~~', i + 2);
      if (close !== -1) {
        tokens.push({ kind: 'strike', raw: line.slice(i, close + 2), content: line.slice(i + 2, close) });
        i = close + 2;
        continue;
      }
    }

    // Spoiler: ||text|| (Telegram-specific, sometimes emitted directly)
    if (c2 === '||') {
      const close = line.indexOf('||', i + 2);
      if (close !== -1) {
        tokens.push({ kind: 'spoiler', raw: line.slice(i, close + 2), content: line.slice(i + 2, close) });
        i = close + 2;
        continue;
      }
    }

    // Italic: *text* (single, not part of **) — only if next char is not space and not *
    if (c === '*' && line[i + 1] !== '*' && line[i + 1] !== ' ' && line[i + 1] !== undefined) {
      // find closing single * not preceded by *
      let j = i + 1;
      while (j < n) {
        if (line[j] === '*' && line[j + 1] !== '*' && line[j - 1] !== ' ') {
          tokens.push({ kind: 'italic', raw: line.slice(i, j + 1), content: line.slice(i + 1, j) });
          i = j + 1;
          break;
        }
        j++;
      }
      if (j < n) continue;
    }

    // Italic: _text_ (CommonMark also allows _) — only when not part of __
    if (c === '_' && line[i + 1] !== '_' && line[i - 1] !== '_' && line[i + 1] !== ' ' && line[i + 1] !== undefined) {
      let j = i + 1;
      while (j < n) {
        if (line[j] === '_' && line[j + 1] !== '_' && line[j - 1] !== ' ' && line[j - 1] !== '_') {
          tokens.push({ kind: 'italic', raw: line.slice(i, j + 1), content: line.slice(i + 1, j) });
          i = j + 1;
          break;
        }
        j++;
      }
      if (j < n) continue;
    }

    // Link: [text](url)
    if (c === '[') {
      const closeBracket = line.indexOf(']', i + 1);
      if (closeBracket !== -1 && line[closeBracket + 1] === '(') {
        const closeParen = line.indexOf(')', closeBracket + 2);
        if (closeParen !== -1) {
          tokens.push({
            kind: 'link',
            raw: line.slice(i, closeParen + 1),
            content: line.slice(i + 1, closeBracket),
            url: line.slice(closeBracket + 2, closeParen),
          });
          i = closeParen + 1;
          continue;
        }
      }
    }

    // Plain text — consume up to the next marker char
    let j = i;
    while (j < n) {
      const ch = line[j];
      const next2 = line.slice(j, j + 2);
      if (next2 === '**' || next2 === '__' || next2 === '~~' || next2 === '||') break;
      if (ch === '*' || ch === '_' || ch === '[' || ch === '`') break;
      j++;
    }
    if (j === i) {
      tokens.push({ kind: 'text', raw: c });
      i++;
    } else {
      tokens.push({ kind: 'text', raw: line.slice(i, j) });
      i = j;
    }
  }

  return tokens;
}

function renderTokens(tokens: Token[]): string {
  return tokens
    .map((t) => {
      switch (t.kind) {
        case 'text':
          return escapeMarkdownV2(t.raw);
        case 'bold':
          return `*${renderInnerMarkdown(t.content ?? '')}*`;
        case 'italic':
          return `_${renderInnerMarkdown(t.content ?? '')}_`;
        case 'underline':
          return `__${renderInnerMarkdown(t.content ?? '')}__`;
        case 'strike':
          return `~${renderInnerMarkdown(t.content ?? '')}~`;
        case 'spoiler':
          return `||${renderInnerMarkdown(t.content ?? '')}||`;
        case 'link': {
          const inner = renderInnerMarkdown(t.content ?? '');
          const url = (t.url ?? '').replace(/([\\)])/g, '\\$1');
          return `[${inner}](${url})`;
        }
        default:
          return '';
      }
    })
    .join('');
}

/**
 * Render the inside of a formatting marker. The Telegram parser still
 * recognizes nested formatting (e.g. *bold _and italic_ inside*) so we
 * tokenize again recursively. Plain text inside is still subject to
 * escaping.
 */
function renderInnerMarkdown(raw: string): string {
  return renderTokens(tokenizeLine(raw));
}

/**
 * Pull fenced code blocks out of the source so they never touch the
 * tokenizer. Returns the source with placeholders + a list of
 * already-rendered code segments to splice back in.
 */
function extractCodeFences(text: string): { stripped: string; fences: string[] } {
  const fences: string[] = [];
  const pattern = /```([^\n`]*)\n([\s\S]*?)\n```/g;
  const stripped = text.replace(pattern, (_m, lang: string, body: string) => {
    const langTrim = (lang || '').trim();
    // Inside a code fence, Telegram only requires escaping ` and \. The
    // body is otherwise opaque.
    const escaped = body.replace(/[`\\]/g, '\\$&');
    const opener = langTrim ? '```' + escapeMarkdownV2(langTrim) : '```';
    fences.push(`${opener}\n${escaped}\n\`\`\``);
    return `\x00FENCE${fences.length - 1}\x00`;
  });
  return { stripped, fences };
}

function extractInlineCode(text: string): { stripped: string; spans: string[] } {
  const spans: string[] = [];
  const pattern = /`([^`\n]+)`/g;
  const stripped = text.replace(pattern, (_m, body: string) => {
    const escaped = body.replace(/[`\\]/g, '\\$&');
    spans.push('`' + escaped + '`');
    return `\x00CODEI${spans.length - 1}\x00`;
  });
  return { stripped, spans };
}

function restorePlaceholders(text: string, fences: string[], inlines: string[]): string {
  return text
    .replace(/\x00FENCE(\d+)\x00/g, (_m, idx: string) => fences[Number(idx)] ?? '')
    .replace(/\x00CODEI(\d+)\x00/g, (_m, idx: string) => inlines[Number(idx)] ?? '');
}

/**
 * Convert one logical line. Handles:
 *  - `## Heading` → `*Heading*` (any heading level)
 *  - `> quote`    → `>quote` (MV2 blockquote — keeps the marker, escapes rest)
 *  - `- item` / `* item` / `+ item` → `• item`
 *  - horizontal rules `---` / `***` / `___` → dropped
 *  - everything else: tokenize → escape → render
 */
function convertLine(line: string): string | null {
  // Horizontal rules — drop entirely
  if (/^\s*([-*_])\1{2,}\s*$/.test(line)) return null;

  // Headings (any level 1-6)
  const heading = line.match(/^\s*#{1,6}\s+(.+?)\s*$/);
  if (heading) {
    return `*${renderInnerMarkdown(heading[1])}*`;
  }

  // Blockquote (MV2 supports `>` at start of line; subsequent lines also
  // get `>` to extend the quote). We render the marker literally then
  // escape the rest.
  const quote = line.match(/^>\s?(.*)$/);
  if (quote) {
    return `>${renderTokens(tokenizeLine(quote[1]))}`;
  }

  // Bullet list — replace `-`/`*`/`+` with `•`. Indent preserved.
  const bullet = line.match(/^(\s*)[-*+]\s+(.*)$/);
  if (bullet) {
    return `${bullet[1]}• ${renderTokens(tokenizeLine(bullet[2]))}`;
  }

  // Numbered list — render the number, escape its trailing dot
  const numbered = line.match(/^(\s*)(\d+)\.\s+(.*)$/);
  if (numbered) {
    return `${numbered[1]}${numbered[2]}\\. ${renderTokens(tokenizeLine(numbered[3]))}`;
  }

  return renderTokens(tokenizeLine(line));
}

/**
 * Top-level: take Claude's CommonMark output and produce a valid
 * Telegram MarkdownV2 string. Code segments pass through untouched (with
 * minimal `\` / ` escaping). Everything else is rendered token-by-token
 * with full MV2 escaping for punctuation.
 */
export function markdownToTelegramV2(input: string): string {
  if (!input) return input;

  const { stripped: noFences, fences } = extractCodeFences(input);
  const { stripped: noCode, spans } = extractInlineCode(noFences);

  const lines = noCode.split('\n');
  const out: string[] = [];
  for (const ln of lines) {
    const converted = convertLine(ln);
    if (converted !== null) out.push(converted);
  }
  const joined = out.join('\n');

  return restorePlaceholders(joined, fences, spans);
}
