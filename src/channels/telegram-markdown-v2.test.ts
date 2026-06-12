import { describe, it, expect } from 'vitest';
import { markdownToTelegramV2, escapeMarkdownV2 } from './telegram-markdown-v2.js';

describe('escapeMarkdownV2', () => {
  it('escapes every MV2 special character', () => {
    expect(escapeMarkdownV2('a.b!c-d=e')).toBe('a\\.b\\!c\\-d\\=e');
  });
  it('escapes brackets and parens', () => {
    expect(escapeMarkdownV2('hi (you) [there]')).toBe('hi \\(you\\) \\[there\\]');
  });
  it('escapes backslash', () => {
    expect(escapeMarkdownV2('a\\b')).toBe('a\\\\b');
  });
});

describe('markdownToTelegramV2', () => {
  it('converts **bold** to *bold*', () => {
    expect(markdownToTelegramV2('**hello**')).toBe('*hello*');
  });

  it('converts *italic* to _italic_', () => {
    expect(markdownToTelegramV2('*hello*')).toBe('_hello_');
  });

  it('converts _italic_ to _italic_', () => {
    expect(markdownToTelegramV2('_hello_')).toBe('_hello_');
  });

  it('converts __underline__ via __text__ form', () => {
    // Our heuristic treats __ as underline in MV2
    expect(markdownToTelegramV2('__hi__')).toBe('__hi__');
  });

  it('converts ~~strike~~ to ~strike~', () => {
    expect(markdownToTelegramV2('~~gone~~')).toBe('~gone~');
  });

  it('preserves spoilers ||x||', () => {
    expect(markdownToTelegramV2('||secret||')).toBe('||secret||');
  });

  it('escapes punctuation in plain text', () => {
    expect(markdownToTelegramV2('Hello, world! Today is 2026-05-22.')).toBe(
      'Hello, world\\! Today is 2026\\-05\\-22\\.',
    );
  });

  it('escapes inside bold content too', () => {
    expect(markdownToTelegramV2('**Today is 2026-05-22!**')).toBe('*Today is 2026\\-05\\-22\\!*');
  });

  it('converts ## Heading to *Heading*', () => {
    expect(markdownToTelegramV2('## Daily Report')).toBe('*Daily Report*');
  });

  it('converts ### Heading to *Heading*', () => {
    expect(markdownToTelegramV2('### Sub')).toBe('*Sub*');
  });

  it('converts # H1 to *H1*', () => {
    expect(markdownToTelegramV2('# Big')).toBe('*Big*');
  });

  it('converts list bullets', () => {
    expect(markdownToTelegramV2('- one\n- two')).toBe('• one\n• two');
  });

  it('converts asterisk bullets too', () => {
    expect(markdownToTelegramV2('* one\n* two')).toBe('• one\n• two');
  });

  it('escapes the dot in numbered lists', () => {
    expect(markdownToTelegramV2('1. first\n2. second')).toBe('1\\. first\n2\\. second');
  });

  it('drops horizontal rules', () => {
    expect(markdownToTelegramV2('above\n---\nbelow')).toBe('above\nbelow');
  });

  it('preserves links and escapes the inner text', () => {
    expect(markdownToTelegramV2('[click here!](https://example.com)')).toBe('[click here\\!](https://example.com)');
  });

  it('preserves inline code byte-for-byte (only escapes ` and \\)', () => {
    expect(markdownToTelegramV2('use `npm install` to set up')).toBe('use `npm install` to set up');
  });

  it('preserves fenced code blocks with language', () => {
    const input = '```python\nprint("hi")\n```';
    const expected = '```python\nprint("hi")\n```';
    expect(markdownToTelegramV2(input)).toBe(expected);
  });

  it('renders blockquotes', () => {
    expect(markdownToTelegramV2('> wisdom from above')).toBe('>wisdom from above');
  });

  it('handles mixed real-world message', () => {
    const input = [
      '## Daily Standup',
      '',
      '- **Completed:** Fixed bug in `auth.ts`',
      '- *In progress:* Plane integration',
      '- ~~Blocked~~ on DevOps',
      '',
      'See [PR #123](https://github.com/x/y/pull/123) for details.',
    ].join('\n');

    const result = markdownToTelegramV2(input);
    expect(result).toContain('*Daily Standup*');
    expect(result).toContain('• *Completed:* Fixed bug in `auth.ts`');
    expect(result).toContain('• _In progress:_ Plane integration');
    expect(result).toContain('• ~Blocked~ on DevOps');
    expect(result).toContain('[PR \\#123](https://github.com/x/y/pull/123)');
  });

  it('handles empty input', () => {
    expect(markdownToTelegramV2('')).toBe('');
  });

  it('handles plain text with no markdown', () => {
    expect(markdownToTelegramV2('hello world')).toBe('hello world');
  });
});
