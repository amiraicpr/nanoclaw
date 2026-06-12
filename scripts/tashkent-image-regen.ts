/**
 * Re-generate the image of an already-published post and swap it via
 * Telegram Bot API `editMessageMedia`. Useful when the original image
 * came out weird and the operator wants a do-over without removing the
 * post.
 *
 * Usage:
 *   bun run scripts/tashkent-image-regen.ts <chat_id> <photo_message_id> [theme override]
 *
 * Example:
 *   bun run scripts/tashkent-image-regen.ts -1003508120976 142
 *   bun run scripts/tashkent-image-regen.ts -1003508120976 142 "ночной Чорсу, фонари, лица людей"
 *
 * If no theme override is given, reads the rubric from the publish-log
 * and uses a generic «city / atmosphere» theme.
 */

import { readFileSync, existsSync } from "node:fs";
import { SCRIPTS_DATA, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { generateImage, type ImageMood } from "./lib/image.ts";
import { notifyAlerts } from "./lib/publish.ts";

interface PublishEntry { ts: string; rubric: string; lang: string; chat_id: string; photo_message_id?: number; text_message_id?: number; snippet?: string }

function lookupPost(chatId: string, photoMsgId: number): PublishEntry | null {
  const p = `${SCRIPTS_DATA}/published-posts.jsonl`;
  if (!existsSync(p)) return null;
  for (const line of readFileSync(p, "utf8").split("\n")) {
    if (!line.trim()) continue;
    try {
      const e = JSON.parse(line) as PublishEntry;
      if (e.chat_id === chatId && e.photo_message_id === photoMsgId) return e;
    } catch {}
  }
  return null;
}

const MOOD_BY_RUBRIC: Record<string, ImageMood> = {
  today: "neutral", morning: "neutral",
  digest: "neutral", lifehack: "neutral", "city-guide": "neutral",
  old: "history", citizens: "neutral", weekend: "celebratory",
  hero: "celebratory", analytics: "neutral", welcome: "neutral",
};

async function editMessageMedia(token: string, chatId: string, messageId: number, photo: Buffer): Promise<boolean> {
  const form = new FormData();
  form.append("chat_id", chatId);
  form.append("message_id", String(messageId));
  form.append("media", JSON.stringify({ type: "photo", media: "attach://photo" }));
  form.append("photo", new Blob([photo], { type: "image/png" }), "regen.png");
  const res = await fetch(`https://api.telegram.org/bot${token}/editMessageMedia`, { method: "POST", body: form });
  const body = await res.json();
  if (!body.ok) {
    console.error(`editMessageMedia failed: ${body.error_code} ${body.description}`);
    return false;
  }
  return true;
}

async function main(): Promise<void> {
  const [chatId, photoMsgIdStr, ...themeParts] = process.argv.slice(2);
  if (!chatId || !photoMsgIdStr) {
    console.error("Usage: bun run scripts/tashkent-image-regen.ts <chat_id> <photo_message_id> [theme override]");
    process.exit(1);
  }
  const photoMsgId = parseInt(photoMsgIdStr, 10);
  if (!Number.isInteger(photoMsgId)) { console.error("photo_message_id must be integer"); process.exit(1); }

  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const entry = lookupPost(chatId, photoMsgId);
  const rubric = entry?.rubric ?? "unknown";
  const themeFromCli = themeParts.join(" ").trim();
  const theme = themeFromCli || (entry?.snippet?.slice(0, 80) ?? "Ташкент, городское настроение, дневной свет");
  const mood = MOOD_BY_RUBRIC[rubric] ?? "neutral";

  console.log(`Regen for chat=${chatId} msg=${photoMsgId} rubric=${rubric}`);
  console.log(`Theme: ${theme}`);
  console.log(`Mood:  ${mood}`);

  const image = await generateImage({ theme, mood, key: orKey });
  if (!image) {
    console.error("image generation failed");
    process.exit(1);
  }

  if (process.env.DRY_RUN === "1") {
    const path = `/tmp/regen-${Date.now()}.png`;
    require("node:fs").writeFileSync(path, image);
    console.log(`Image saved to ${path} — not applied`);
    return;
  }

  const token = readBotToken();
  const ok = await editMessageMedia(token, chatId, photoMsgId, image);
  if (ok) {
    console.log(`✅ replaced image at ${chatId}/${photoMsgId}`);
    await notifyAlerts(token, `🖼 image-regen: replaced image at ${chatId}/${photoMsgId} (rubric=${rubric})`);
  } else {
    console.error("regen failed");
    process.exit(1);
  }
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try { await notifyAlerts(readBotToken(), `❌ tashkent-image-regen fatal: ${err instanceof Error ? err.message : err}`); } catch {}
  process.exit(1);
});
