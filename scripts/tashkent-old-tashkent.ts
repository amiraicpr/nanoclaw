/**
 * Weekly «🏛 Старый Ташкент» rubric — historical place/figure/event vignettes.
 * State-tracked rotation from `tashkent-old-places.json`.
 *
 * Schedule: Tue 18:00 Tashkent. Cost: ~$0.04.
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

const RUBRIC = "old";
const PLACES_FILE = "tashkent-old-places.json";
const STATE_FILE = "tashkent-old-state.json";

interface PlaceEntry {
  id: string;
  title_ru: string; title_uz: string; title_en: string;
  ru: string; uz: string; en: string;
  image_brief: string;
}
interface PlacesFile { entries: PlaceEntry[]; }

function loadPlaces(): PlaceEntry[] {
  return (JSON.parse(readFileSync(`${SCRIPTS_DATA}/${PLACES_FILE}`, "utf8")) as PlacesFile).entries;
}

interface Wrapping {
  ru: { intro: string; outro: string };
  uz: { intro: string; outro: string };
  en: { intro: string; outro: string };
}

async function generateWrapping(place: PlaceEntry, key: string): Promise<Wrapping | null> {
  const prompt = `You are a warm editor for a Tashkent channel family. Three sibling channels (RU/UZ-Latin/EN) publish a weekly «Старый Ташкент» vignette about a historical place, figure, or moment.

This week's vignette (verified — DO NOT modify or restate the body):
  Title: ${place.title_ru} / ${place.title_uz} / ${place.title_en}
  RU body: ${place.ru}
  UZ body: ${place.uz}
  EN body: ${place.en}

For EACH language, produce TWO short framing lines:
- intro: 1 sentence, max 140 chars — warm "let's remember…" hook, doesn't restate facts.
- outro: 1 sentence, max 140 chars — warm reflection or invitation. NOT preachy.

Tone: RU warm journalistic nostalgic · UZ standard literary NO Cyrillic · EN friendly editor.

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
  ru: "🏛 **Старый Ташкент**",
  uz: "🏛 **Eski Toshkent**",
  en: "🏛 **Old Tashkent**",
};
function buildPostMd(lang: Lang, place: PlaceEntry, w: Wrapping): string {
  const title = lang === "ru" ? place.title_ru : lang === "uz" ? place.title_uz : place.title_en;
  const body  = lang === "ru" ? place.ru       : lang === "uz" ? place.uz       : place.en;
  return [HEADER[lang], "", `_${w[lang].intro}_`, "", `**${title}**`, "", body, "", `_${w[lang].outro}_`, "", SUBSCRIBE[lang]].join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-old starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const places = loadPlaces();
  if (places.length === 0) {
    const msg = `❌ tashkent-old: places file empty`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  const state = loadRotationState(STATE_FILE);
  const place = pickNext(places, state);
  console.log(`Picked: ${place.id} (${place.title_ru})`);

  const coverage = rotationCoverage(places, state);
  if (coverage >= 0.9 && process.env.DRY_RUN !== "1") {
    await notifyAlerts(readBotToken(), `📊 tashkent-old pool nearly exhausted: ${Math.round(coverage * 100)}% used. Add new entries to ${PLACES_FILE}.`);
  }

  const wrapping = await generateWrapping(place, orKey);
  if (!wrapping) {
    const msg = `❌ tashkent-old: wrapping failed for ${place.id}`;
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
    const msg = `❌ tashkent-old QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({ theme: place.image_brief, mood: "history", key: orKey });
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
      const path = `/tmp/old-${Date.now()}.png`;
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
    await notifyAlerts(token, `⚠️ tashkent-old partial failure ${tashkentIso()} (${place.id}):\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-old done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-old fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
