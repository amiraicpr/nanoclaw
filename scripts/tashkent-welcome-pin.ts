/**
 * One-shot script to publish + pin a welcome post in each Tashkent channel.
 *
 * Idempotent: writes `tashkent-welcome-pinned.json` after success and skips on
 * subsequent runs. FORCE=1 to re-publish (deletes old pin via tashkent-delete
 * if needed — that's a manual step).
 *
 * Run once:
 *   bun run scripts/tashkent-welcome-pin.ts
 * Preview only:
 *   DRY_RUN=1 bun run scripts/tashkent-welcome-pin.ts
 */

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { CHANNELS, SUBSCRIBE, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken } from "./lib/config.ts";
import { sendMessageWithRetry, notifyAlerts, markdownToMv2 } from "./lib/publish.ts";
import { appendPublish } from "./lib/publish-log.ts";

const STATE_FILE = `${SCRIPTS_DATA}/tashkent-welcome-pinned.json`;

const WELCOME_MD: Record<Lang, string> = {
  ru: `👋 **Добро пожаловать!**

Это **Ташкент Сегодня** — ежедневный кадр города. Тёплый, секулярный, современный.

📅 **Расписание выпусков (время Ташкент):**

🌅 каждый день · 08:00 — Доброе утро
📅 каждый день · 09:00 — Сегодня в Ташкенте
📰 каждый день · 18:00 — Дайджест дня

💡 понедельник · 16:00 — Лайфхак недели
🏛 вторник · 18:00 — Старый Ташкент
🎤 среда · 17:00 — Голос горожан
🎪 четверг · 17:00 — Что в выходные
🌟 пятница · 19:00 — Герой недели
🍽 суббота · 17:00 — Гид по городу
📊 воскресенье · 19:00 — Аналитика недели

🎯 **Наша редакция:**
- Радость о городе, а не негатив
- Светская современная подача
- Проверенные факты, без выдумок
- Тёплый, человечный тон

Подписывайся на сёстринские каналы на узбекском и английском:

${SUBSCRIBE.ru}

_Подготовлено Amir AI · CPR Media Lab_`,

  uz: `👋 **Xush kelibsiz!**

Bu **Toshkent Bugun** — shaharning kundalik kadri. Iliq, sekulyar, zamonaviy.

📅 **Chiqishlar jadvali (Toshkent vaqti):**

🌅 har kuni · 08:00 — Xayrli tong
📅 har kuni · 09:00 — Bugun Toshkentda
📰 har kuni · 18:00 — Kunlik dayjest

💡 dushanba · 16:00 — Hafta hiyla-nayrangi
🏛 seshanba · 18:00 — Eski Toshkent
🎤 chorshanba · 17:00 — Shahar ovozi
🎪 payshanba · 17:00 — Dam olish kunlarida
🌟 juma · 19:00 — Hafta qahramoni
🍽 shanba · 17:00 — Shahar bo'ylab
📊 yakshanba · 19:00 — Hafta tahlili

🎯 **Bizning tahririyatimiz:**
- Salbiy emas, balki shahar haqida quvonch
- Sekulyar, zamonaviy uslub
- Tekshirilgan faktlar, hech qanday to'qima emas
- Iliq, insoniy ohang

Rus va ingliz tilidagi opa-singil kanallarga obuna bo'ling:

${SUBSCRIBE.uz}

_Amir AI tomonidan tayyorlandi · CPR Media Lab_`,

  en: `👋 **Welcome!**

This is **Tashkent Today** — a daily snapshot of the city. Warm, secular, modern.

📅 **Publishing schedule (Tashkent time):**

🌅 daily · 08:00 — Good morning
📅 daily · 09:00 — Today in Tashkent
📰 daily · 18:00 — Daily digest

💡 Monday · 16:00 — Tip of the week
🏛 Tuesday · 18:00 — Old Tashkent
🎤 Wednesday · 17:00 — Voice of the city
🎪 Thursday · 17:00 — This weekend
🌟 Friday · 19:00 — Hero of the week
🍽 Saturday · 17:00 — City guide
📊 Sunday · 19:00 — Week in numbers

🎯 **Our editorial line:**
- Joy about the city, not negativity
- Secular, modern voice
- Verified facts, no fabrications
- Warm, human tone

Subscribe to the Russian and Uzbek sibling channels:

${SUBSCRIBE.en}

_Curated by Amir AI · CPR Media Lab_`,
};

interface State {
  pinned: Record<string, { message_id: number; at: string }>; // chatId → info
}

function loadState(): State {
  if (!existsSync(STATE_FILE)) return { pinned: {} };
  try { return JSON.parse(readFileSync(STATE_FILE, "utf8")) as State; }
  catch { return { pinned: {} }; }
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
  if (!body.ok) {
    console.error(`pinChatMessage failed for ${chatId}: ${body.error_code} ${body.description}`);
    return false;
  }
  return true;
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-welcome-pin starting`);

  const state = loadState();
  const todo = CHANNELS.filter((ch) => !state.pinned[ch.chatId] || process.env.FORCE === "1");
  if (todo.length === 0) {
    console.log("All 3 channels already have a pinned welcome post. Use FORCE=1 to redo.");
    return;
  }
  console.log(`Will pin in: ${todo.map((c) => c.username).join(", ")}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of todo) {
      console.log(`\n=== ${ch.username} (${ch.lang}) ===`);
      console.log(await markdownToMv2(WELCOME_MD[ch.lang]));
    }
    return;
  }

  const token = readBotToken();
  const failed: string[] = [];

  for (const ch of todo) {
    try {
      const mv2 = await markdownToMv2(WELCOME_MD[ch.lang]);
      const mid = await sendMessageWithRetry(token, ch.chatId, mv2.slice(0, 4096));
      const pinned = await pinMessage(token, ch.chatId, mid);
      if (!pinned) throw new Error("pin failed");

      appendPublish({
        ts: new Date().toISOString(),
        rubric: "welcome",
        lang: ch.lang, username: ch.username, chat_id: ch.chatId,
        text_message_id: mid,
        snippet: "Welcome + schedule (pinned)",
      });
      state.pinned[ch.chatId] = { message_id: mid, at: new Date().toISOString() };
      saveState(state);
      console.log(`✅ ${ch.lang} → @${ch.username} message_id=${mid} pinned`);
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      console.error(`❌ ${ch.username}: ${reason}`);
      failed.push(`${ch.username}: ${reason}`);
    }
  }

  if (failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-welcome-pin partial failure:\n${failed.join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-welcome-pin done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-welcome-pin fatal: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
