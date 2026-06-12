/**
 * Weekly «💡 Лайфхак недели» rubric. Picks the longest-not-used hack from
 * `tashkent-lifehacks.json`, lightly humanizes via Haiku, generates image,
 * publishes to 3 channels. State-tracked rotation.
 *
 * Reliability is delegated to `scripts/lib/*` — same standard as the daily
 * rubrics: retry, alerts to SMM group, QC, partial-fail tolerance.
 *
 * Cost per run: ~$0.04. Schedule: Mon 16:00 Tashkent.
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

const RUBRIC = "lifehack";
const HACKS_FILE = "tashkent-lifehacks.json";
const STATE_FILE = "tashkent-lifehack-state.json";

interface Hack {
  id: string;
  title_ru: string; title_uz: string; title_en: string;
  ru: string; uz: string; en: string;
  category: string;
}
interface HacksFile { entries: Hack[]; }

function loadHacks(): Hack[] {
  return (JSON.parse(readFileSync(`${SCRIPTS_DATA}/${HACKS_FILE}`, "utf8")) as HacksFile).entries;
}

interface Wrapping {
  ru: { intro: string; outro: string };
  uz: { intro: string; outro: string };
  en: { intro: string; outro: string };
  image_brief: string;
}

async function generateWrapping(hack: Hack, key: string): Promise<Wrapping | null> {
  const prompt = `You are a warm editor for a Tashkent channel family. Three sibling channels (RU/UZ-Latin/EN) publish a weekly «Лайфхак недели» — a practical Tashkent life hack.

This week's hack (verified — DO NOT modify or restate the body):
  Title: ${hack.title_ru} / ${hack.title_uz} / ${hack.title_en}
  RU body: ${hack.ru}
  UZ body: ${hack.uz}
  EN body: ${hack.en}
  Category: ${hack.category}

For EACH language, produce TWO short framing lines + an image brief:
- intro: 1 sentence, max 130 chars — warm hook, NOT restating the hack.
- outro: 1 sentence, max 140 chars — warm closing. DO NOT mention any bot.

Tone: RU warm practical · UZ standard literary NO Cyrillic · EN friendly editor.

ALSO:
- image_brief: 4-7 Russian words for the illustration.

Return JSON only:
{
  "ru": {"intro": "...", "outro": "..."},
  "uz": {"intro": "...", "outro": "..."},
  "en": {"intro": "...", "outro": "..."},
  "image_brief": "..."
}`;

  return await callHaikuJson<Wrapping>(
    prompt, key,
    (p): p is Wrapping => {
      if (!p || typeof p !== "object") return false;
      const w = p as Wrapping;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        if (typeof w[lang]?.intro !== "string" || typeof w[lang]?.outro !== "string") return false;
      }
      return typeof w.image_brief === "string";
    },
    { maxTokens: 900 },
  );
}

const HEADER: Record<Lang, string> = {
  ru: "💡 **Лайфхак недели**",
  uz: "💡 **Hafta hiyla-nayrangi**",
  en: "💡 **Tip of the week**",
};
function buildPostMd(lang: Lang, hack: Hack, w: Wrapping): string {
  const title = lang === "ru" ? hack.title_ru : lang === "uz" ? hack.title_uz : hack.title_en;
  const body  = lang === "ru" ? hack.ru       : lang === "uz" ? hack.uz       : hack.en;
  return [HEADER[lang], "", `_${w[lang].intro}_`, "", `**${title}**`, "", body, "", `_${w[lang].outro}_`, "", SUBSCRIBE[lang]].join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-lifehack starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const hacks = loadHacks();
  if (hacks.length === 0) {
    const msg = `❌ tashkent-lifehack: hacks file empty`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  const state = loadRotationState(STATE_FILE);
  const hack = pickNext(hacks, state);
  console.log(`Picked: ${hack.id} (${hack.title_ru})`);
  if (state.used[hack.id]) console.log(`Last used: ${state.used[hack.id]}`);

  const coverage = rotationCoverage(hacks, state);
  if (coverage >= 0.9 && process.env.DRY_RUN !== "1") {
    await notifyAlerts(readBotToken(), `📊 tashkent-lifehack pool nearly exhausted: ${Math.round(coverage * 100)}% used. Add new entries to ${HACKS_FILE} soon.`);
  }

  const wrapping = await generateWrapping(hack, orKey);
  if (!wrapping) {
    const msg = `❌ tashkent-lifehack: wrapping generation failed for ${hack.id}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const qc = qcCheck({
    ru: { body: hack.ru + " " + wrapping.ru.intro + " " + wrapping.ru.outro },
    uz: { body: hack.uz + " " + wrapping.uz.intro + " " + wrapping.uz.outro },
    en: { body: hack.en + " " + wrapping.en.intro + " " + wrapping.en.outro },
  }, { minBody: 80, maxBody: 2000 });
  if (!qc.ok) {
    const msg = `❌ tashkent-lifehack QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({ theme: wrapping.image_brief, mood: "neutral", key: orKey });
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", hack, wrapping),
    uz: buildPostMd("uz", hack, wrapping),
    en: buildPostMd("en", hack, wrapping),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/lifehack-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });
  markUsed(state, hack.id);
  saveRotationState(STATE_FILE, state);

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-lifehack partial failure ${tashkentIso()} (${hack.id}):\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-lifehack done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-lifehack fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
