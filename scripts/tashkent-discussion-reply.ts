/**
 * Post a reply in a discussion group from the host (via Bot API).
 *
 * Usage:
 *   bun run scripts/tashkent-discussion-reply.ts <chat_id> <reply_to_msg_id> "<markdown text>"
 *   bun run scripts/tashkent-discussion-reply.ts <chat_id> 0                "<markdown text>"   # standalone (no reply)
 *
 * Examples:
 *   bun run scripts/tashkent-discussion-reply.ts -1003963813440 42 "Спасибо за вопрос, разберём в пятницу 🌟"
 *   bun run scripts/tashkent-discussion-reply.ts -1003729509961 0  "Эй, привет!"
 *
 * Bot is admin in all 3 discussion groups (delete + pin rights),
 * so it can post freely. Use sparingly — reader-facing tone matters.
 *
 * The text is run through MarkdownV2 sanitiser, so write in regular
 * markdown (`**bold**`, `_italic_`, `[link](url)`).
 */

import { CHANNELS } from "./lib/channels.ts";
import { readBotToken } from "./lib/config.ts";
import { markdownToMv2, notifyAlerts } from "./lib/publish.ts";
import { appendPublish } from "./lib/publish-log.ts";

const DISCUSSION_LANG: Record<string, "ru" | "uz" | "en"> = Object.fromEntries(
  CHANNELS.map((c) => [c.discussionChatId, c.lang]),
);

async function main(): Promise<void> {
  const [chatId, replyToStr, ...textParts] = process.argv.slice(2);
  if (!chatId || replyToStr === undefined || textParts.length === 0) {
    console.error('Usage: bun run scripts/tashkent-discussion-reply.ts <chat_id> <reply_to_msg_id> "<text>"');
    console.error("  Use reply_to_msg_id=0 to post without quoting.");
    process.exit(1);
  }
  const replyTo = parseInt(replyToStr, 10);
  const text = textParts.join(" ");

  if (!DISCUSSION_LANG[chatId]) {
    console.error(`Warning: chat_id ${chatId} is not a known discussion group. Posting anyway.`);
  }

  const token = readBotToken();
  const mv2 = await markdownToMv2(text);
  const body: Record<string, unknown> = {
    chat_id: chatId,
    text: mv2.slice(0, 4096),
    parse_mode: "MarkdownV2",
    disable_web_page_preview: true,
  };
  if (replyTo > 0) body.reply_to_message_id = replyTo;

  const res = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const respBody = await res.json();
  if (!respBody.ok) {
    console.error(`sendMessage failed: ${respBody.error_code} ${respBody.description}`);
    await notifyAlerts(token, `❌ discussion-reply failed in ${chatId}: ${respBody.description}`);
    process.exit(1);
  }
  const newMid = respBody.result.message_id;
  appendPublish({
    ts: new Date().toISOString(),
    rubric: "discussion-reply",
    lang: DISCUSSION_LANG[chatId] ?? "ru",
    username: "(discussion)",
    chat_id: chatId,
    text_message_id: newMid,
    snippet: text.replace(/[\\*_`]/g, "").slice(0, 80),
  });
  console.log(`✅ replied in ${chatId} (reply_to=${replyTo || "—"}) → message_id=${newMid}`);
}

main().catch((err) => { console.error("fatal:", err); process.exit(1); });
