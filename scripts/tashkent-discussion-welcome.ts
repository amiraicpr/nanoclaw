/**
 * Pin a welcome message in each discussion group linked to the channels.
 * Idempotent: state file remembers the pinned message_id per discussion
 * chat; second run is a no-op unless FORCE=1.
 *
 * Run once:
 *   bun run scripts/tashkent-discussion-welcome.ts
 */

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { CHANNELS, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken } from "./lib/config.ts";
import { sendMessageWithRetry, notifyAlerts, markdownToMv2 } from "./lib/publish.ts";

const STATE_FILE = `${SCRIPTS_DATA}/tashkent-discussion-welcome-pinned.json`;

const WELCOME: Record<Lang, string> = {
  ru: `👋 **Добро пожаловать в комментарии!**

Это discussion-чат канала [@TashkentSegodnia](https://t.me/TashkentSegodnia) — здесь живёт обсуждение наших публикаций.

📝 **Правила:**
- Тепло и по-человечески
- Без оскорблений, спама, политики, рекламы
- Без религиозной агитации (мы светский канал)
- Если у тебя вопрос про город — задавай, постараемся разобрать в рубрике 🎤 *Голос горожан*

🚫 **Что удаляется без предупреждения:**
ссылки на инвестпирамиды · мат · политические манифесты · реклама без согласования

🌟 Будем рады твоим мыслям, реакциям, личным историям про Ташкент!`,

  uz: `👋 **Izohlarga xush kelibsiz!**

Bu [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) kanali bilan bog'liq muhokama chati — bu yerda bizning postlarimiz muhokama qilinadi.

📝 **Qoidalar:**
- Iliq va insoniy
- Haqorat, spam, siyosat, reklama yo'q
- Diniy targ'ibot yo'q (biz sekulyar kanalmiz)
- Shahar haqida savolingiz bo'lsa — yozing, 🎤 *Shahar ovozi* rubrikasida ko'rib chiqamiz

🚫 **Ogohlantirmasdan o'chiriladi:**
investitsiya piramidalariga havolalar · so'kinish · siyosiy bayonotlar · kelishilmagan reklama

🌟 Sizning fikrlaringiz, reaksiyalaringiz, Toshkent haqidagi shaxsiy hikoyalaringizdan mamnun bo'lamiz!`,

  en: `👋 **Welcome to comments!**

This is the discussion chat for the [@TashkentTodayNews](https://t.me/TashkentTodayNews) channel — where our posts are discussed.

📝 **Rules:**
- Warm and human
- No insults, spam, politics, advertising
- No religious campaigning (we're a secular channel)
- If you have a question about the city — ask, we'll try to feature it in the 🎤 *Voice of the city* rubric

🚫 **Removed without warning:**
investment pyramid links · profanity · political manifestos · unsolicited advertising

🌟 We welcome your thoughts, reactions, and personal stories about Tashkent!`,
};

interface State { pinned: Record<string, { message_id: number; at: string }> }

function loadState(): State {
  if (!existsSync(STATE_FILE)) return { pinned: {} };
  try { return JSON.parse(readFileSync(STATE_FILE, "utf8")) as State; } catch { return { pinned: {} }; }
}
function saveState(s: State): void {
  writeFileSync(STATE_FILE, JSON.stringify(s, null, 2));
}

async function pinMessage(token: string, chatId: string, messageId: number): Promise<boolean> {
  const res = await fetch(`https://api.telegram.org/bot${token}/pinChatMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, message_id: messageId, disable_notification: true }),
  });
  const body = await res.json();
  if (!body.ok) console.error(`pin failed for ${chatId}: ${body.error_code} ${body.description}`);
  return Boolean(body.ok);
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-discussion-welcome starting`);
  const state = loadState();
  const todo = CHANNELS.filter((ch) => !state.pinned[ch.discussionChatId] || process.env.FORCE === "1");
  if (todo.length === 0) {
    console.log("All 3 discussion groups already have a pinned welcome. FORCE=1 to redo.");
    return;
  }

  if (process.env.DRY_RUN === "1") {
    for (const ch of todo) {
      console.log(`\n=== ${ch.username} discussion (${ch.discussionChatId}, lang=${ch.lang}) ===`);
      console.log(await markdownToMv2(WELCOME[ch.lang]));
    }
    return;
  }

  const token = readBotToken();
  const failed: string[] = [];

  for (const ch of todo) {
    try {
      const mv2 = await markdownToMv2(WELCOME[ch.lang]);
      const mid = await sendMessageWithRetry(token, ch.discussionChatId, mv2.slice(0, 4096));
      const pinned = await pinMessage(token, ch.discussionChatId, mid);
      if (!pinned) throw new Error("pin failed");
      state.pinned[ch.discussionChatId] = { message_id: mid, at: new Date().toISOString() };
      saveState(state);
      console.log(`✅ ${ch.username} discussion (${ch.discussionChatId}) message_id=${mid} pinned`);
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      console.error(`❌ ${ch.username} discussion: ${reason}`);
      failed.push(`${ch.username}: ${reason}`);
    }
  }

  if (failed.length > 0) await notifyAlerts(token, `⚠️ tashkent-discussion-welcome partial failure:\n${failed.join("\n")}`);
  console.log(`[${new Date().toISOString()}] tashkent-discussion-welcome done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try { await notifyAlerts(readBotToken(), `❌ tashkent-discussion-welcome fatal: ${err instanceof Error ? err.message : err}`); } catch {}
  process.exit(1);
});
