import { describe, it, expect, vi, afterEach } from 'vitest';
import {
  hasRichFeatures,
  hasStyling,
  toRichMarkdown,
  sendRichOrFallback,
  sendMv2OrPlain,
  editRichOrFallback,
  editMv2OrPlain,
  richDeliver,
  RICH_LIMITS,
} from './telegram-rich.js';

describe('hasRichFeatures', () => {
  it('detects GFM pipe tables', () => {
    const md = '| A | B |\n|:--|--:|\n| 1 | 2 |';
    expect(hasRichFeatures(md)).toBe(true);
  });
  it('detects block structure: headings, quotes, details, footnotes, block formulas', () => {
    expect(hasRichFeatures('## Title')).toBe(true);
    expect(hasRichFeatures('> quote')).toBe(true);
    expect(hasRichFeatures('<details><summary>x</summary>y</details>')).toBe(true);
    expect(hasRichFeatures('<aside>pull quote<cite>me</cite></aside>')).toBe(true);
    expect(hasRichFeatures('note[^1]')).toBe(true);
    expect(hasRichFeatures('$$E=mc^2$$')).toBe(true);
    expect(hasRichFeatures('```math\nx^2\n```')).toBe(true);
  });
  it('does NOT treat plain inline styling as a rich-card trigger', () => {
    // bold/italic/links/lists/code render fine as a normal MV2 message — they
    // belong to hasStyling, not the heavyweight rich pathway.
    expect(hasRichFeatures('a **bold** word')).toBe(false);
    expect(hasRichFeatures('see [link](https://t.me)')).toBe(false);
    expect(hasRichFeatures('- item')).toBe(false);
    expect(hasRichFeatures('1. item')).toBe(false);
    expect(hasRichFeatures('```\ncode\n```')).toBe(false);
    expect(hasRichFeatures('an *italic* word')).toBe(false);
  });
  it('returns false for plain prose and bare text', () => {
    expect(hasRichFeatures('just a normal sentence, nothing fancy.')).toBe(false);
    expect(hasRichFeatures('')).toBe(false);
    expect(hasRichFeatures('email me at a@b.com or call +1234567890')).toBe(false);
  });
  it('does not misfire on arithmetic asterisks or pipes without a separator', () => {
    expect(hasRichFeatures('маржа 5 * 3 = 15 за квартал')).toBe(false);
    expect(hasRichFeatures('столбцы a | b | c без разделителя')).toBe(false);
    expect(hasRichFeatures('если 5 < 3 то ложь')).toBe(false);
  });
});

describe('hasStyling', () => {
  it('detects inline styling, lists, code, links', () => {
    expect(hasStyling('a **bold** word')).toBe(true);
    expect(hasStyling('an *italic* word')).toBe(true);
    expect(hasStyling('__also bold__')).toBe(true);
    expect(hasStyling('~~strike~~')).toBe(true);
    expect(hasStyling('see [link](https://t.me)')).toBe(true);
    expect(hasStyling('- item')).toBe(true);
    expect(hasStyling('1. item')).toBe(true);
    expect(hasStyling('use `code` here')).toBe(true);
    expect(hasStyling('```\nblock\n```')).toBe(true);
  });
  it('returns false for plain prose, block structure, and arithmetic', () => {
    expect(hasStyling('just a normal sentence.')).toBe(false);
    expect(hasStyling('')).toBe(false);
    expect(hasStyling('маржа 5 * 3 = 15')).toBe(false);
  });
});

describe('toRichMarkdown', () => {
  it('passes GFM through and does not mangle snake_case', () => {
    const md = '| col | val |\n|--|--|\n| some_var_name | 1 |';
    expect(toRichMarkdown(md)).toContain('some_var_name');
  });
  it('clamps to the rich char limit', () => {
    const big = 'x'.repeat(RICH_LIMITS.maxChars + 100);
    const out = toRichMarkdown(big);
    expect(out.length).toBeLessThanOrEqual(RICH_LIMITS.maxChars);
    expect(out.endsWith('…')).toBe(true);
  });
});

describe('sendRichOrFallback', () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(handler: (method: string, body: any) => any) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: any) => {
        const method = url.split('/').pop()!;
        const body = JSON.parse(init.body);
        return { json: async () => handler(method, body) };
      }),
    );
  }

  it('sends via rich when sendRichMessage succeeds', async () => {
    const calls: string[] = [];
    stubFetch((method, body) => {
      calls.push(method);
      expect(body.rich_message.markdown).toBeTruthy();
      return { ok: true, result: { message_id: 1 } };
    });
    const r = await sendRichOrFallback('TOK', 42, '## hi');
    expect(r).toMatchObject({ ok: true, via: 'rich', messageId: 1 });
    expect(calls).toEqual(['sendRichMessage']);
  });

  it('falls back to MarkdownV2 when rich is rejected', async () => {
    const calls: string[] = [];
    stubFetch((method, body) => {
      calls.push(method);
      if (method === 'sendRichMessage') return { ok: false, error_code: 400, description: 'bad rich' };
      expect(body.parse_mode).toBe('MarkdownV2');
      return { ok: true, result: { message_id: 2 } };
    });
    const r = await sendRichOrFallback('TOK', 42, '## hi');
    expect(r).toMatchObject({ ok: true, via: 'markdownv2', messageId: 2 });
    expect(r.error).toContain('rich: 400');
    expect(calls).toEqual(['sendRichMessage', 'sendMessage']);
  });

  it('falls back to plain text when both rich and MV2 fail', async () => {
    stubFetch((method, body) => {
      if (method === 'sendRichMessage') return { ok: false, error_code: 400, description: 'bad rich' };
      if (body.parse_mode === 'MarkdownV2') return { ok: false, error_code: 400, description: 'bad mv2' };
      return { ok: true, result: { message_id: 3 } };
    });
    const r = await sendRichOrFallback('TOK', 42, '## hi');
    expect(r).toMatchObject({ ok: true, via: 'plain', messageId: 3 });
  });

  it('passes reply / thread / silent params through', async () => {
    let captured: any;
    stubFetch((_method, body) => {
      captured = body;
      return { ok: true, result: { message_id: 9 } };
    });
    await sendRichOrFallback('TOK', 42, '## hi', {
      replyToMessageId: 7,
      messageThreadId: 5,
      disableNotification: true,
    });
    expect(captured.reply_parameters).toEqual({ message_id: 7, allow_sending_without_reply: true });
    expect(captured.message_thread_id).toBe(5);
    expect(captured.disable_notification).toBe(true);
  });

  it('returns ok:false when every tier fails', async () => {
    stubFetch(() => ({ ok: false, error_code: 500, description: 'down' }));
    const r = await sendRichOrFallback('TOK', 42, '## hi');
    expect(r.ok).toBe(false);
  });

  it('sets allow_sending_without_reply on reply_parameters', async () => {
    let captured: any;
    stubFetch((_m, body) => {
      captured = body;
      return { ok: true, result: { message_id: 1 } };
    });
    await sendRichOrFallback('TOK', 42, '## hi', { replyToMessageId: 7 });
    expect(captured.reply_parameters).toEqual({ message_id: 7, allow_sending_without_reply: true });
  });
});

describe('sendMv2OrPlain', () => {
  afterEach(() => vi.unstubAllGlobals());
  function stubFetch(handler: (method: string, body: any) => any) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: any) => {
        const method = url.split('/').pop()!;
        return { json: async () => handler(method, JSON.parse(init.body)) };
      }),
    );
  }

  it('sends MarkdownV2 directly without trying the rich method first', async () => {
    const calls: string[] = [];
    stubFetch((method, body) => {
      calls.push(method);
      expect(body.parse_mode).toBe('MarkdownV2');
      return { ok: true, result: { message_id: 5 } };
    });
    const r = await sendMv2OrPlain('TOK', 42, 'a **bold** word');
    expect(r).toMatchObject({ ok: true, via: 'markdownv2', messageId: 5 });
    expect(calls).toEqual(['sendMessage']); // never calls sendRichMessage
  });

  it('carries the prior (rich) error forward when MV2 succeeds', async () => {
    stubFetch(() => ({ ok: true, result: { message_id: 6 } }));
    const r = await sendMv2OrPlain('TOK', 42, '**x**', {}, 'rich: 400 bad rich');
    expect(r).toMatchObject({ ok: true, via: 'markdownv2', messageId: 6, error: 'rich: 400 bad rich' });
  });

  it('falls back to plain text when MV2 fails, surfacing the latest error', async () => {
    stubFetch((_method, body) => {
      if (body.parse_mode === 'MarkdownV2') return { ok: false, error_code: 400, description: 'bad mv2' };
      return { ok: true, result: { message_id: 7 } };
    });
    const r = await sendMv2OrPlain('TOK', 42, '**x**');
    expect(r).toMatchObject({ ok: true, via: 'plain', messageId: 7 });
    expect(r.error).toContain('mv2: 400');
  });
});

describe('editRichOrFallback', () => {
  afterEach(() => vi.unstubAllGlobals());
  function stubFetch(handler: (method: string, body: any) => any) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: any) => {
        const method = url.split('/').pop()!;
        return { json: async () => handler(method, JSON.parse(init.body)) };
      }),
    );
  }

  it('edits via editMessageText + rich_message when rich succeeds', async () => {
    const calls: any[] = [];
    stubFetch((method, body) => {
      calls.push({ method, body });
      expect(body.chat_id).toBe(42);
      expect(body.message_id).toBe(900);
      expect(body.rich_message.markdown).toBeTruthy();
      return { ok: true, result: { message_id: 900 } };
    });
    const r = await editRichOrFallback('TOK', 42, 900, '## updated');
    expect(r).toMatchObject({ ok: true, via: 'rich', messageId: 900 });
    expect(calls).toEqual([{ method: 'editMessageText', body: expect.objectContaining({ message_id: 900 }) }]);
  });

  it('falls back to a MarkdownV2 edit when rich_message is rejected', async () => {
    const calls: string[] = [];
    stubFetch((method, body) => {
      calls.push(method);
      if (body.rich_message) return { ok: false, error_code: 400, description: 'no rich edit' };
      expect(body.parse_mode).toBe('MarkdownV2');
      return { ok: true, result: { message_id: 900 } };
    });
    const r = await editRichOrFallback('TOK', 42, 900, '## updated');
    expect(r).toMatchObject({ ok: true, via: 'markdownv2', messageId: 900 });
    expect(r.error).toContain('rich: 400');
    expect(calls).toEqual(['editMessageText', 'editMessageText']);
  });

  it('editMv2OrPlain edits without trying rich first', async () => {
    const calls: any[] = [];
    stubFetch((method, body) => {
      calls.push(body.rich_message ? 'rich' : (body.parse_mode ?? 'plain'));
      return { ok: true, result: { message_id: 901 } };
    });
    const r = await editMv2OrPlain('TOK', 42, 901, 'a **bold** edit');
    expect(r).toMatchObject({ ok: true, via: 'markdownv2', messageId: 901 });
    expect(calls).toEqual(['MarkdownV2']);
  });
});

describe('richDeliver', () => {
  afterEach(() => vi.unstubAllGlobals());
  function stubFetch(handler: (method: string, body: any) => any) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: any) => {
        const method = url.split('/').pop()!;
        return { json: async () => handler(method, JSON.parse(init.body)) };
      }),
    );
  }

  it('encodes the returned id as composite chatId:messageId', async () => {
    stubFetch(() => ({ ok: true, result: { message_id: 947 } }));
    const out = await richDeliver('TOK', 'telegram:33823108', null, {
      kind: 'chat',
      content: { text: '| a | b |\n|--|--|\n| 1 | 2 |' },
    });
    expect(out).toMatchObject({ handled: true, id: '33823108:947', via: 'rich' });
  });

  it('parses the forum topic id into message_thread_id', async () => {
    let captured: any;
    stubFetch((_m, body) => {
      captured = body;
      return { ok: true, result: { message_id: 5 } };
    });
    await richDeliver('TOK', 'telegram:-100123', 'telegram:-100123:42', {
      kind: 'chat',
      content: { markdown: '## hi' },
    });
    expect(captured.message_thread_id).toBe(42);
  });

  it('does not handle edits, reactions, ask_question, files, or plain text', async () => {
    stubFetch(() => ({ ok: true, result: { message_id: 1 } }));
    const base = 'telegram:1';
    expect(
      (await richDeliver('T', base, null, { content: { operation: 'edit', messageId: 'x', text: '## h' } })).handled,
    ).toBe(false);
    expect((await richDeliver('T', base, null, { content: { type: 'ask_question', title: 't' } })).handled).toBe(false);
    expect((await richDeliver('T', base, null, { content: { text: '## h' }, files: [{}] })).handled).toBe(false);
    expect((await richDeliver('T', base, null, { content: { text: 'plain prose' } })).handled).toBe(false);
    // link_notice carries a URL button the bridge must render — never rich-route it.
    expect(
      (await richDeliver('T', base, null, { content: { type: 'link_notice', text: '## hi', buttons: [] } })).handled,
    ).toBe(false);
  });

  it('does not handle (so caller falls back) when every send tier fails', async () => {
    stubFetch(() => ({ ok: false, error_code: 400, description: 'too long' }));
    const out = await richDeliver('T', 'telegram:1', null, { content: { text: '## big' } });
    expect(out.handled).toBe(false);
    expect(out.error).toBeTruthy();
  });
});
