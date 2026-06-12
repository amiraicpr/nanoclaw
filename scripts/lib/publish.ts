/**
 * Telegram Bot API send wrappers + retry + partial-failure-tolerant publish.
 *
 * Every rubric script calls `publishAll(...)` instead of rolling its own
 * for-loop over channels. This standardizes:
 *   - 429 retry with backoff honoring retry_after
 *   - photo + text together (one channel-publish event)
 *   - publish-log append on success
 *   - per-channel failure isolation
 *   - alert to the SMM group on partial failure
 *
 * Also exposes:
 *   - `notifyAlerts(token, text)` — fire-and-forget alert to ALERTS_CHAT_ID
 *   - `markdownToMv2(md)` — dynamic-import + apply markdownToTelegramV2
 *   - `sendPhotoWithRetry`, `sendMessageWithRetry` — building blocks
 */

import { ALERTS_CHAT_ID, NANOCLAW_DIST } from "./config.ts";
import { CHANNELS, type Channel, type Lang } from "./channels.ts";
import { appendPublish } from "./publish-log.ts";

interface TelegramResponse<T> { ok: boolean; result?: T; error_code?: number; description?: string; parameters?: { retry_after?: number } }
interface TelegramMessage { message_id: number }

const MAX_RETRIES = 3;

export async function sendPhotoWithRetry(token: string, chatId: string, photo: Buffer, filename = "post.png"): Promise<number> {
  for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
    const form = new FormData();
    form.append("chat_id", chatId);
    form.append("photo", new Blob([photo], { type: "image/png" }), filename);
    const res = await fetch(`https://api.telegram.org/bot${token}/sendPhoto`, { method: "POST", body: form });
    const body = await res.json() as TelegramResponse<TelegramMessage>;
    if (body.ok && body.result) return body.result.message_id;
    if (body.error_code === 429) {
      const wait = (body.parameters?.retry_after ?? 5) * 1000;
      console.warn(`429 on sendPhoto, attempt ${attempt}, waiting ${wait}ms`);
      await new Promise((r) => setTimeout(r, wait));
      continue;
    }
    throw new Error(`sendPhoto: ${body.error_code} ${body.description}`);
  }
  throw new Error("sendPhoto: retries exhausted");
}

export async function sendMessageWithRetry(token: string, chatId: string, text: string): Promise<number> {
  for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
    const res = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, text, parse_mode: "MarkdownV2", disable_web_page_preview: true }),
    });
    const body = await res.json() as TelegramResponse<TelegramMessage>;
    if (body.ok && body.result) return body.result.message_id;
    if (body.error_code === 429) {
      const wait = (body.parameters?.retry_after ?? 5) * 1000;
      console.warn(`429 on sendMessage, attempt ${attempt}, waiting ${wait}ms`);
      await new Promise((r) => setTimeout(r, wait));
      continue;
    }
    throw new Error(`sendMessage: ${body.error_code} ${body.description}`);
  }
  throw new Error("sendMessage: retries exhausted");
}

/** Fire-and-forget alert to the SMM group (or whatever ALERTS_CHAT_ID resolves to). */
export async function notifyAlerts(token: string, text: string): Promise<void> {
  try {
    await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: ALERTS_CHAT_ID, text, disable_web_page_preview: true }),
    });
  } catch (err) {
    console.error(`notifyAlerts failed: ${err instanceof Error ? err.message : err}`);
  }
}

let _mv2: ((md: string) => string) | null = null;
/** Dynamic-import the host's markdownToTelegramV2 — cached after first call. */
export async function markdownToMv2(md: string): Promise<string> {
  if (!_mv2) {
    const mod = await import(`${NANOCLAW_DIST}/channels/telegram-markdown-v2.js`);
    _mv2 = mod.markdownToTelegramV2;
  }
  return _mv2!(md);
}

export interface PublishRequest {
  /** Rubric short id for the publish-log: "morning", "today", "digest", etc. */
  rubric: string;
  /** Markdown content per language (will be MV2-converted internally). */
  md: Record<Lang, string>;
  /** Optional image (PNG bytes). If omitted, text-only post. */
  image?: Buffer | null;
  /** Snippet builder per language (defaults to first 80 chars of MV2-stripped text). */
  snippetFor?: (lang: Lang, md: string) => string;
}

export interface PublishResult {
  succeeded: Channel[];
  failed: Array<{ ch: Channel; reason: string }>;
}

/**
 * Publish one rubric's content to all three sibling channels. Partial-failure
 * tolerant — one channel's failure doesn't block the others. Each successful
 * (photo + text) tuple is appended to the publish-log for undo.
 *
 * On any failure (any of the 3 channels): caller is expected to alert.
 */
export async function publishAll(token: string, req: PublishRequest): Promise<PublishResult> {
  const succeeded: Channel[] = [];
  const failed: Array<{ ch: Channel; reason: string }> = [];

  const mv2ByLang: Record<Lang, string> = {} as Record<Lang, string>;
  for (const ch of CHANNELS) {
    mv2ByLang[ch.lang] = await markdownToMv2(req.md[ch.lang]);
  }

  for (const ch of CHANNELS) {
    try {
      const photoMid = req.image ? await sendPhotoWithRetry(token, ch.chatId, req.image, `${req.rubric}.png`) : undefined;
      const textMid  = await sendMessageWithRetry(token, ch.chatId, mv2ByLang[ch.lang].slice(0, 4096));
      const snippet = req.snippetFor
        ? req.snippetFor(ch.lang, mv2ByLang[ch.lang])
        : mv2ByLang[ch.lang].replace(/[\\*_`]/g, "").slice(0, 80);
      appendPublish({
        ts: new Date().toISOString(),
        rubric: req.rubric,
        lang: ch.lang, username: ch.username, chat_id: ch.chatId,
        photo_message_id: photoMid, text_message_id: textMid,
        snippet,
      });
      succeeded.push(ch);
      console.log(`✅ ${ch.lang} → @${ch.username}`);
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      console.error(`❌ ${ch.lang} → @${ch.username}: ${reason}`);
      failed.push({ ch, reason });
    }
  }
  return { succeeded, failed };
}
