/**
 * Weekly «🎤 Голос горожан» rubric — civic Q&A from
 * `tashkent-citizens-voice.json`. State-tracked rotation.
 *
 * Schedule: Wed 17:00 Tashkent. Cost: ~$0.04.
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

const RUBRIC = "citizens";
const QUESTIONS_FILE = "tashkent-citizens-voice.json";
const STATE_FILE = "tashkent-citizens-state.json";

interface Question {
  id: string;
  topic_ru: string; topic_uz: string; topic_en: string;
  hint: string;
  category: string;
}
interface QuestionsFile { entries: Question[]; }

function loadQuestions(): Question[] {
  return (JSON.parse(readFileSync(`${SCRIPTS_DATA}/${QUESTIONS_FILE}`, "utf8")) as QuestionsFile).entries;
}

interface Answer {
  ru: { intro: string; answer: string; outro: string };
  uz: { intro: string; answer: string; outro: string };
  en: { intro: string; answer: string; outro: string };
  image_brief: string;
}

async function generateAnswer(q: Question, key: string): Promise<Answer | null> {
  const prompt = `You are a warm, well-informed local editor for a Tashkent channel family. Three sibling channels (RU/UZ-Latin/EN) publish a weekly «Voice of citizens» rubric where readers' civic / urban-life questions are answered.

This week's question:
  Topic (RU): ${q.topic_ru}
  Topic (UZ): ${q.topic_uz}
  Topic (EN): ${q.topic_en}
  Category: ${q.category}
  Background hints (use as factual anchor — verify-feel facts, don't invent more):
  ${q.hint}

For EACH language (ru / uz / en) produce:
- intro: 1 sentence, max 140 chars — warm opening, NEVER claim a specific person submitted.
- answer: 3-5 sentences, max 600 chars — practical answer using the hint as anchor. Do NOT invent NEW addresses, phone numbers, or websites that aren't in the hint.
- outro: 1 sentence, max 140 chars — warm closing. DO NOT mention any bot.

Tone: RU practical not officialese · UZ standard literary NO Cyrillic · EN friendly editor.

ALSO produce:
- image_brief: 4-7 Russian words for the illustration.

Return JSON only:
{
  "ru": {"intro": "...", "answer": "...", "outro": "..."},
  "uz": {"intro": "...", "answer": "...", "outro": "..."},
  "en": {"intro": "...", "answer": "...", "outro": "..."},
  "image_brief": "..."
}`;

  return await callHaikuJson<Answer>(
    prompt, key,
    (p): p is Answer => {
      if (!p || typeof p !== "object") return false;
      const a = p as Answer;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        if (typeof a[lang]?.intro !== "string" || typeof a[lang]?.answer !== "string" || typeof a[lang]?.outro !== "string") return false;
      }
      return typeof a.image_brief === "string";
    },
    { maxTokens: 1600 },
  );
}

const HEADER: Record<Lang, string> = {
  ru: "🎤 **Голос горожан**",
  uz: "🎤 **Shahar ovozi**",
  en: "🎤 **Voice of the city**",
};
function buildPostMd(lang: Lang, q: Question, a: Answer): string {
  const topic = lang === "ru" ? q.topic_ru : lang === "uz" ? q.topic_uz : q.topic_en;
  return [HEADER[lang], "", `_${a[lang].intro}_`, "", `**❓ ${topic}**`, "", a[lang].answer, "", `_${a[lang].outro}_`, "", SUBSCRIBE[lang]].join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-citizens starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const questions = loadQuestions();
  if (questions.length === 0) {
    const msg = `❌ tashkent-citizens: questions file empty`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  const state = loadRotationState(STATE_FILE);
  const q = pickNext(questions, state);
  console.log(`Picked: ${q.id} (${q.topic_ru})`);

  const coverage = rotationCoverage(questions, state);
  if (coverage >= 0.9 && process.env.DRY_RUN !== "1") {
    await notifyAlerts(readBotToken(), `📊 tashkent-citizens pool nearly exhausted: ${Math.round(coverage * 100)}% used. Add new entries to ${QUESTIONS_FILE}.`);
  }

  const answer = await generateAnswer(q, orKey);
  if (!answer) {
    const msg = `❌ tashkent-citizens: answer generation failed for ${q.id}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const qc = qcCheck({
    ru: { body: answer.ru.intro + " " + answer.ru.answer + " " + answer.ru.outro },
    uz: { body: answer.uz.intro + " " + answer.uz.answer + " " + answer.uz.outro },
    en: { body: answer.en.intro + " " + answer.en.answer + " " + answer.en.outro },
  }, { minBody: 80, maxBody: 2000 });
  if (!qc.ok) {
    const msg = `❌ tashkent-citizens QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({ theme: answer.image_brief, mood: "neutral", key: orKey });
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", q, answer),
    uz: buildPostMd("uz", q, answer),
    en: buildPostMd("en", q, answer),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/citizens-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });
  markUsed(state, q.id);
  saveRotationState(STATE_FILE, state);

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-citizens partial failure ${tashkentIso()} (${q.id}):\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-citizens done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-citizens fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
