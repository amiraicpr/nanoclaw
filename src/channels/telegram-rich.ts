/**
 * Telegram Rich Messages (Bot API, June 11 2026).
 *
 * Telegram's `sendRichMessage` method sends a structured message whose body
 * is given as a single Markdown- or HTML-formatted *string* via the
 * `InputRichMessage` object: `{ markdown: "..." }` or `{ html: "..." }`.
 * Exactly one of the two must be set.
 *
 * The "Rich Markdown" dialect is GitHub-Flavored-Markdown-compatible and
 * adds — for the FIRST time in the Bot API — native rendering of:
 *   - pipe tables  | a | b |  with alignment and `**bold**` cells
 *   - real headings `# .. ######`
 *   - ordered/unordered/task lists, nested
 *   - block quotations `>` (with `<cite>` credit) and pull quotes `<aside>`
 *   - collapsible `<details><summary>..</summary>..</details>`
 *   - fenced code with language, `==marked==`, `||spoiler||`, footnotes `[^id]`
 *   - `$inline$` / `$$block$$` LaTeX, `<sub>`/`<sup>`/`<u>` via HTML tags
 *
 * Because the dialect is GFM, the raw Markdown our agents already write
 * renders correctly with NO MarkdownV2-style escaping. Intraword underscores
 * (`snake_case`, Russian) are NOT treated as italic — the chronic MV2 pain
 * point — so we feed agent Markdown through almost unchanged.
 *
 * This module:
 *   - hasRichFeatures(md)     — is the content worth the rich pathway?
 *   - toRichMarkdown(md)      — light normalization for the `markdown` field
 *   - sendRichMessage(...)    — raw POST to sendRichMessage (grammY v0.0.6
 *                               doesn't type a 4-day-old method, so raw HTTP)
 *   - sendRichOrFallback(...) — rich → MarkdownV2 → plain, never throws
 *
 * The fallback chain is load-bearing: a rich send can fail on a transient
 * API error, and some old clients may not render rich content well, so we
 * always degrade to the existing `markdownToTelegramV2` converter.
 */

import { markdownToTelegramV2 } from './telegram-markdown-v2.js';

const DEFAULT_API_ROOT = 'https://api.telegram.org';

/** Hard limits from the Bot API "Rich Message Limits" section. */
export const RICH_LIMITS = {
  maxChars: 32768,
  maxBlocks: 500,
  maxNesting: 16,
  maxTableColumns: 20,
} as const;

export interface RichSendOpts {
  replyToMessageId?: number;
  messageThreadId?: number;
  disableNotification?: boolean;
  /** Override the API root (tests). Defaults to https://api.telegram.org */
  apiRoot?: string;
}

export type RichSendVia = 'rich' | 'markdownv2' | 'plain';

export interface RichSendResult {
  ok: boolean;
  via: RichSendVia;
  messageId?: number;
  /** Description of the last error encountered (even when a later step succeeded). */
  error?: string;
}

/**
 * Does this Markdown carry BLOCK-LEVEL structure that only Rich Messages
 * render natively — tables, headings, block quotations, collapsible/aside
 * HTML, footnotes, block formulas? These are the "document" features that
 * MarkdownV2 cannot represent at all, so they justify the rich-card pathway.
 *
 * Plain inline styling (bold/italic/links/lists/code) does NOT qualify — see
 * `hasStyling`. Those render fine as an ordinary MarkdownV2 message and don't
 * need to be promoted to a rich card; keeping them out avoids turning every
 * one-bold-word reply into a heavyweight rich message.
 */
export function hasRichFeatures(md: string): boolean {
  if (!md) return false;
  // GFM pipe table: a row of pipes followed by a |---|:--:| separator line.
  if (/^[^\n]*\|[^\n]*\n[ \t]*\|?[ \t]*:?-{1,}:?[ \t]*(\|[ \t]*:?-{1,}:?[ \t]*)+\|?[ \t]*$/m.test(md)) {
    return true;
  }
  return (
    /(?:^|\n)#{1,6}\s+\S/.test(md) || // # heading
    /(?:^|\n)\s*>/.test(md) || // > block quotation
    /(?:^|\n)\s*\$\$/.test(md) || // $$ block formula
    /(?:^|\n)\s*```math/.test(md) || // ```math block
    /\[\^[^\]]+\]/.test(md) || // [^footnote]
    /<(details|summary|aside|cite|figure|figcaption|blockquote|footer)\b/i.test(md) // rich block HTML tags
  );
}

/**
 * Does this Markdown contain ordinary INLINE styling that MarkdownV2 renders
 * fine as a normal text message (bold/italic/strike/code/lists/links)? Used
 * by the senior-bot hook to decide between the MV2 path and a plain
 * pass-through — it is NOT a rich-card trigger. Returns false for truly plain
 * prose so the plugin can send it natively (no escaping round-trip).
 *
 * `hasRichFeatures` takes precedence: callers check rich first, then this.
 */
export function hasStyling(md: string): boolean {
  if (!md) return false;
  return (
    /(?:^|\n)\s*[-*+]\s+\S/.test(md) || // unordered / task list
    /(?:^|\n)\s*\d+\.\s+\S/.test(md) || // ordered list
    /```/.test(md) || // fenced code block
    /`[^`\n]+`/.test(md) || // `inline code`
    /\*\*[^*\n]+\*\*/.test(md) || // **bold**
    /__[^_\n]+__/.test(md) || // __bold__
    /(?:^|[^*])\*[^*\s][^*\n]*\*/.test(md) || // *italic*
    /~~[^~\n]+~~/.test(md) || // ~~strike~~
    /==[^=\n]+==/.test(md) || // ==marked==
    /\|\|[^\n]+\|\|/.test(md) || // ||spoiler||
    /\[[^\]]+\]\([^)]+\)/.test(md) // [link](url)
  );
}

/**
 * Normalize agent Markdown for the Rich `markdown` field. Currently near
 * identity — the dialect is GFM, so agent output is already valid. We only
 * trim a trailing whitespace run and clamp to the rich char limit, leaving a
 * single hook point for future per-quirk fixups.
 */
export function toRichMarkdown(md: string): string {
  let out = md.replace(/[ \t]+$/gm, '').replace(/\n{4,}/g, '\n\n\n');
  if (out.length > RICH_LIMITS.maxChars) {
    out = out.slice(0, RICH_LIMITS.maxChars - 1) + '…';
  }
  return out;
}

interface TgResponse {
  ok: boolean;
  result?: { message_id?: number };
  error_code?: number;
  description?: string;
}

/** Per-request network timeout. Must stay well under the hook's own timeout
 * (15s in ~/.claude/settings.json) so a hung send can't get the hook killed
 * mid-flight — which could let the message send AND the plugin resend it. */
const FETCH_TIMEOUT_MS = 8000;

async function callBotApi(
  apiRoot: string,
  token: string,
  method: string,
  body: Record<string, unknown>,
): Promise<TgResponse> {
  const res = await fetch(`${apiRoot}/bot${token}/${method}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
  });
  return (await res.json()) as TgResponse;
}

function baseParams(chatId: string | number, opts: RichSendOpts): Record<string, unknown> {
  const p: Record<string, unknown> = { chat_id: chatId };
  if (opts.replyToMessageId != null) {
    // allow_sending_without_reply: if the target message was deleted, send
    // anyway rather than 400 — otherwise all three fallback tiers fail on the
    // same dangling reference and the message is dropped.
    p.reply_parameters = { message_id: opts.replyToMessageId, allow_sending_without_reply: true };
  }
  if (opts.messageThreadId != null) p.message_thread_id = opts.messageThreadId;
  if (opts.disableNotification) p.disable_notification = true;
  return p;
}

/**
 * Raw `sendRichMessage` call. Sends the given Markdown as the rich body.
 * Throws only on network failure; an API-level rejection returns ok:false.
 */
export async function sendRichMessage(
  token: string,
  chatId: string | number,
  markdown: string,
  opts: RichSendOpts = {},
): Promise<TgResponse> {
  const apiRoot = opts.apiRoot ?? DEFAULT_API_ROOT;
  return callBotApi(apiRoot, token, 'sendRichMessage', {
    ...baseParams(chatId, opts),
    rich_message: { markdown: toRichMarkdown(markdown) },
  });
}

/**
 * MarkdownV2 → plain text tier chain over a single text-carrying method
 * (`sendMessage` for new messages, `editMessageText` for edits). `target`
 * holds the params that identify where the text goes (chat_id [+ reply/thread]
 * for sends; chat_id + message_id for edits). `priorError` carries forward an
 * earlier (e.g. rich) failure so the returned `error` reflects the whole chain.
 */
async function textTiers(
  apiRoot: string,
  token: string,
  method: 'sendMessage' | 'editMessageText',
  target: Record<string, unknown>,
  markdown: string,
  priorError?: string,
): Promise<RichSendResult> {
  let lastError = priorError;

  // 1) MarkdownV2
  try {
    const r = await callBotApi(apiRoot, token, method, {
      ...target,
      text: markdownToTelegramV2(markdown),
      parse_mode: 'MarkdownV2',
    });
    if (r.ok) return { ok: true, via: 'markdownv2', messageId: r.result?.message_id, error: lastError };
    lastError = `mv2: ${r.error_code} ${r.description ?? ''}`.trim();
  } catch (err) {
    lastError = `mv2: ${err instanceof Error ? err.message : String(err)}`;
  }

  // 2) Plain text
  try {
    const r = await callBotApi(apiRoot, token, method, { ...target, text: markdown });
    if (r.ok) return { ok: true, via: 'plain', messageId: r.result?.message_id, error: lastError };
    lastError = `plain: ${r.error_code} ${r.description ?? ''}`.trim();
  } catch (err) {
    lastError = `plain: ${err instanceof Error ? err.message : String(err)}`;
  }

  return { ok: false, via: 'plain', error: lastError };
}

/**
 * Send `markdown` as a normal text message (MarkdownV2 → plain). Used directly
 * by the senior-bot hook for inline-only styling (no rich card), and as the
 * tail of `sendRichOrFallback`. Never throws.
 */
export async function sendMv2OrPlain(
  token: string,
  chatId: string | number,
  markdown: string,
  opts: RichSendOpts = {},
  priorError?: string,
): Promise<RichSendResult> {
  const apiRoot = opts.apiRoot ?? DEFAULT_API_ROOT;
  return textTiers(apiRoot, token, 'sendMessage', baseParams(chatId, opts), markdown, priorError);
}

/**
 * Send `markdown` as a Rich Message, degrading gracefully:
 *   1. sendRichMessage with the raw Markdown (GFM dialect, no escaping)
 *   2. on failure → MarkdownV2, then plain text (via sendMv2OrPlain)
 * Never throws; returns which path delivered the message.
 */
export async function sendRichOrFallback(
  token: string,
  chatId: string | number,
  markdown: string,
  opts: RichSendOpts = {},
): Promise<RichSendResult> {
  let lastError: string | undefined;

  // 1) Rich
  try {
    const r = await sendRichMessage(token, chatId, markdown, opts);
    if (r.ok) return { ok: true, via: 'rich', messageId: r.result?.message_id };
    lastError = `rich: ${r.error_code} ${r.description ?? ''}`.trim();
  } catch (err) {
    lastError = `rich: ${err instanceof Error ? err.message : String(err)}`;
  }

  // 2+3) MarkdownV2 → plain
  return sendMv2OrPlain(token, chatId, markdown, opts, lastError);
}

/**
 * Raw `editMessageText` carrying a rich body. As of the June-2026 Bot API,
 * editMessageText gained a `rich_message` parameter (symmetric to
 * sendRichMessage) so an already-sent message can be re-rendered as rich.
 * Throws only on network failure; an API-level rejection returns ok:false.
 */
export async function editRichMessage(
  token: string,
  chatId: string | number,
  messageId: number,
  markdown: string,
  opts: { apiRoot?: string } = {},
): Promise<TgResponse> {
  const apiRoot = opts.apiRoot ?? DEFAULT_API_ROOT;
  return callBotApi(apiRoot, token, 'editMessageText', {
    chat_id: chatId,
    message_id: messageId,
    rich_message: { markdown: toRichMarkdown(markdown) },
  });
}

/**
 * Edit message `messageId` to a normal text body (MarkdownV2 → plain), via
 * editMessageText. The inline-styling counterpart to `sendMv2OrPlain` for the
 * edit path. Never throws.
 */
export async function editMv2OrPlain(
  token: string,
  chatId: string | number,
  messageId: number,
  markdown: string,
  opts: { apiRoot?: string } = {},
  priorError?: string,
): Promise<RichSendResult> {
  const apiRoot = opts.apiRoot ?? DEFAULT_API_ROOT;
  return textTiers(apiRoot, token, 'editMessageText', { chat_id: chatId, message_id: messageId }, markdown, priorError);
}

/**
 * Edit message `messageId` to a Rich body, degrading gracefully:
 *   1. editMessageText + rich_message (GFM dialect, no escaping)
 *   2. on failure → MarkdownV2 edit, then plain edit (via editMv2OrPlain)
 * Mirrors `sendRichOrFallback` for the edit path so progress-update edits of a
 * rich message stay rich instead of dropping to MV2. Never throws.
 */
export async function editRichOrFallback(
  token: string,
  chatId: string | number,
  messageId: number,
  markdown: string,
  opts: { apiRoot?: string } = {},
): Promise<RichSendResult> {
  let lastError: string | undefined;

  // 1) Rich
  try {
    const r = await editRichMessage(token, chatId, messageId, markdown, opts);
    if (r.ok) return { ok: true, via: 'rich', messageId: r.result?.message_id ?? messageId };
    lastError = `rich: ${r.error_code} ${r.description ?? ''}`.trim();
  } catch (err) {
    lastError = `rich: ${err instanceof Error ? err.message : String(err)}`;
  }

  // 2+3) MarkdownV2 → plain
  return editMv2OrPlain(token, chatId, messageId, markdown, opts, lastError);
}

/** Minimal shape of a host→adapter outbound message (see adapter.ts). */
export interface OutboundLike {
  kind?: string;
  content?: unknown;
  files?: unknown[];
}

export interface RichDeliverOutcome {
  /** True if the rich path took ownership and DELIVERED the message. When
   * false the caller must fall back to its normal delivery path. */
  handled: boolean;
  /** Composite platform message id (`chatId:messageId`) — the same format the
   * chat-adapter uses, so later edits/reactions can decode it. */
  id?: string;
  via?: RichSendVia;
  error?: string;
}

const NOT_HANDLED: RichDeliverOutcome = { handled: false };

/**
 * Decide whether an outbound nanoclaw message should be sent as a Telegram
 * Rich Message and, if so, send it. Returns `handled:false` (and the caller
 * delivers normally) for: edits, reactions, ask_question cards, file-bearing
 * sends, plain prose, unparseable platform ids, and the case where every rich
 * fallback tier failed (e.g. an oversized message the bridge must chunk).
 *
 * Extracted from the adapter wrapper so the routing + id-encoding is unit- and
 * integration-testable without instantiating the polling bridge.
 */
export async function richDeliver(
  token: string,
  platformId: string,
  threadId: string | null,
  message: OutboundLike,
  opts: { apiRoot?: string } = {},
): Promise<RichDeliverOutcome> {
  const content = message.content as Record<string, unknown> | undefined;
  // Only plain chat messages get the rich treatment. Anything with a `type`
  // (ask_question, link_notice, …) or an `operation` (edit, reaction) is a
  // structured payload the bridge renders specially — leave it alone.
  const isNormalMessage = !!content && !content.operation && !content.type;
  const rawText = content ? (content.markdown as string) || (content.text as string) : undefined;
  const hasFiles = Array.isArray(message.files) && message.files.length > 0;

  if (!isNormalMessage || hasFiles || !rawText || !hasRichFeatures(rawText)) {
    return NOT_HANDLED;
  }

  const tid = threadId ?? platformId;
  const parts = tid.split(':');
  if (parts[0] !== 'telegram' || !parts[1]) return NOT_HANDLED;
  const chatId = parts[1];
  const messageThreadId = parts[2] ? Number(parts[2]) : undefined;

  const result = await sendRichOrFallback(token, chatId, rawText, {
    messageThreadId,
    apiRoot: opts.apiRoot,
  });
  if (!result.ok) {
    // Nothing delivered — let the caller's normal path handle it (chunking, etc).
    return { handled: false, error: result.error };
  }
  // Encode the id the way the chat-adapter does (`chatId:messageId`) so the
  // host can later edit/react to this message.
  const id = result.messageId != null ? `${chatId}:${result.messageId}` : undefined;
  return { handled: true, id, via: result.via, error: result.error };
}
