/**
 * Weekly «🍽 Гид по городу» rubric — city guide picks from
 * `tashkent-city-guide.json`. State-tracked rotation.
 *
 * Schedule: Sat 17:00 Tashkent. Cost: ~$0.04.
 */

import { readFileSync } from "node:fs";
import { CHANNELS, SUBSCRIBE, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { loadRotationState, saveRotationState, pickNext, markUsed, rotationCoverage } from "./lib/rotation.ts";
import { tashkentIso } from "./lib/idempotency.ts";

const RUBRIC = "city-guide";
const GUIDE_FILE = "tashkent-city-guide.json";
const STATE_FILE = "tashkent-city-guide-state.json";

interface Place {
  id: string;
  name_ru: string; name_uz: string; name_en: string;
  category_ru: string; category_uz: string; category_en: string;
  address_ru: string; address_uz: string; address_en: string;
  hours_ru: string; hours_uz: string; hours_en: string;
  ru: string; uz: string; en: string;
  image_brief: string;
}
interface GuideFile { entries: Place[]; }

function loadPlaces(): Place[] {
  return (JSON.parse(readFileSync(`${SCRIPTS_DATA}/${GUIDE_FILE}`, "utf8")) as GuideFile).entries;
}

interface Wrapping {
  ru: { intro: string; outro: string };
  uz: { intro: string; outro: string };
  en: { intro: string; outro: string };
}

async function generateWrapping(place: Place, key: string): Promise<Wrapping | null> {
  const prompt = `You are a warm editor for a Tashkent channel family. Three sibling channels (RU/UZ-Latin/EN) publish a weekly «Гид по городу» — a place worth visiting in Tashkent.

This week's place (verified — DO NOT modify or restate the body):
  Name: ${place.name_ru} / ${place.name_uz} / ${place.name_en}
  Category: ${place.category_ru}
  RU body: ${place.ru}
  UZ body: ${place.uz}
  EN body: ${place.en}

For EACH language, produce TWO short framing lines:
- intro: 1 sentence, max 130 chars — warm hook, doesn't restate description.
- outro: 1 sentence, max 140 chars — warm closing. DO NOT mention any bot.

Tone: RU warm journalistic-light · UZ standard literary NO Cyrillic · EN friendly editor.

Return JSON only:
{
  "ru": {"intro": "...", "outro": "..."},
  "uz": {"intro": "...", "outro": "..."},
  "en": {"intro": "...", "outro": "..."}
}`;

  return await callHaikuJson<Wrapping>(
    prompt, key,
    (p): p is Wrapping => {
      if (!p || typeof p !== "object") return false;
      const w = p as Wrapping;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        if (typeof w[lang]?.intro !== "string" || typeof w[lang]?.outro !== "string") return false;
      }
      return true;
    },
    { maxTokens: 900 },
  );
}

const HEADER: Record<Lang, string> = {
  ru: "🍽 **Гид по городу**",
  uz: "🍽 **Shahar bo'ylab**",
  en: "🍽 **City guide**",
};
const LABELS: Record<Lang, { address: string; hours: string }> = {
  ru: { address: "Адрес", hours: "Часы" },
  uz: { address: "Manzil", hours: "Ish vaqti" },
  en: { address: "Address", hours: "Hours" },
};
function buildPostMd(lang: Lang, place: Place, w: Wrapping): string {
  const name = lang === "ru" ? place.name_ru : lang === "uz" ? place.name_uz : place.name_en;
  const cat  = lang === "ru" ? place.category_ru : lang === "uz" ? place.category_uz : place.category_en;
  const addr = lang === "ru" ? place.address_ru : lang === "uz" ? place.address_uz : place.address_en;
  const hrs  = lang === "ru" ? place.hours_ru : lang === "uz" ? place.hours_uz : place.hours_en;
  const body = lang === "ru" ? place.ru       : lang === "uz" ? place.uz       : place.en;
  const labels = LABELS[lang];
  return [
    HEADER[lang], "",
    `_${w[lang].intro}_`, "",
    `**${name}** · _${cat}_`, "",
    body, "",
    `📍 *${labels.address}:* ${addr}`,
    `🕒 *${labels.hours}:* ${hrs}`, "",
    `_${w[lang].outro}_`, "",
    SUBSCRIBE[lang],
  ].join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-city-guide starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const places = loadPlaces();
  if (places.length === 0) {
    const msg = `❌ tashkent-city-guide: guide file empty`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  const state = loadRotationState(STATE_FILE);
  const place = pickNext(places, state);
  console.log(`Picked: ${place.id} (${place.name_ru})`);

  const coverage = rotationCoverage(places, state);
  if (coverage >= 0.9 && process.env.DRY_RUN !== "1") {
    await notifyAlerts(readBotToken(), `📊 tashkent-city-guide pool nearly exhausted: ${Math.round(coverage * 100)}% used. Add new entries to ${GUIDE_FILE}.`);
  }

  const wrapping = await generateWrapping(place, orKey);
  if (!wrapping) {
    const msg = `❌ tashkent-city-guide: wrapping failed for ${place.id}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const qc = qcCheck({
    ru: { body: place.ru + " " + wrapping.ru.intro + " " + wrapping.ru.outro },
    uz: { body: place.uz + " " + wrapping.uz.intro + " " + wrapping.uz.outro },
    en: { body: place.en + " " + wrapping.en.intro + " " + wrapping.en.outro },
  }, { minBody: 80, maxBody: 2000 });
  if (!qc.ok) {
    const msg = `❌ tashkent-city-guide QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({ theme: place.image_brief, mood: "neutral", key: orKey });
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", place, wrapping),
    uz: buildPostMd("uz", place, wrapping),
    en: buildPostMd("en", place, wrapping),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/city-guide-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });
  markUsed(state, place.id);
  saveRotationState(STATE_FILE, state);

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-city-guide partial failure ${tashkentIso()} (${place.id}):\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-city-guide done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-city-guide fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
