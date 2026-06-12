/**
 * Daily «Сегодня в Ташкенте» / «Bugun Toshkentda» / «Today in Tashkent» post.
 *
 * Fires 09:00 Tashkent every day, one hour after the morning post. Picks
 * the curated entry for today's MM-DD from `tashkent-on-this-day.json`
 * (or seasonal fallback). Reliability is delegated to `scripts/lib/*`:
 *   - idempotency, late-detection, QC, dedup, retry, alerts.
 */

import { readFileSync } from "node:fs";
import { CHANNELS, SUBSCRIBE, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson, polishUzbek } from "./lib/llm.ts";
import { generateImage, type ImageMood } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck, isDuplicate } from "./lib/qc.ts";
import { loadDailyState, saveDailyState, alreadyPublishedToday, markPublishedToday, tashkentIso } from "./lib/idempotency.ts";
import { lateStatus, tashkentHour } from "./lib/cron-stale.ts";

const RUBRIC = "today";
const SCHEDULED_HOUR = 9;
const STATE_FILE = "tashkent-today-state.json";

// ─── Curated entry lookup ──────────────────────────────────────────────────

type EntryKind = "holiday" | "history" | "memorial" | "professional" | "observance";
interface CuratedEntry { ru: string; uz: string; en: string; kind?: EntryKind }

function curatedEntry(): CuratedEntry | null {
  const todayKey = tashkentIso().slice(5); // MM-DD
  try {
    const data = JSON.parse(readFileSync(`${SCRIPTS_DATA}/tashkent-on-this-day.json`, "utf8"));
    const entry = data[todayKey];
    if (entry?.ru && entry?.uz && entry?.en) {
      return { ru: entry.ru, uz: entry.uz, en: entry.en, kind: entry.kind };
    }
  } catch {}
  return null;
}

// ─── Content generation ────────────────────────────────────────────────────

interface PostContent {
  ru: { title: string; body: string };
  uz: { title: string; body: string };
  en: { title: string; body: string };
  image_brief: string;
}

const KIND_TONE: Record<string, string> = {
  holiday:      "celebratory, warm, поздравительный",
  history:      "informative, neutral journalistic",
  memorial:     "respectful, somber, бережный",
  professional: "appreciative, thankful",
  observance:   "light cultural mention",
};

async function generatePost(curated: CuratedEntry | null, key: string): Promise<PostContent | null> {
  const today = new Date();
  const monthDayRu = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(today);
  const monthDayEn = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(today);

  const bodyInstruction = curated
    ? `Use the verified text below in each language — light polish for register OK, DO NOT change facts/dates/names:
  RU: «${curated.ru}»
  UZ: «${curated.uz}»
  EN: «${curated.en}»
Tone hint: ${KIND_TONE[curated.kind ?? "history"]}.
Title hint: 3-6 words capturing the day. Skip the date — it's in the header.`
    : `No verified curated entry for today. Generate a 2-3 sentence «в этот сезон в Ташкенте…» reflection — seasonal, sensory, ${monthDayRu}. Do NOT name specific years, persons, or buildings. Do NOT claim a specific event happened on this date.
Tone: warm, observational, ~250 chars body.
Title hint: 2-4 words evoking the season.`;

  const prompt = `You are writing a daily "Today in Tashkent" / «Сегодня в Ташкенте» / «Bugun Toshkentda» post. One post per day, three sibling Telegram channels (RU/UZ-Latin/EN).

Today: ${monthDayRu} (English: ${monthDayEn}).

${bodyInstruction}

For EACH language (ru / uz / en) produce:
- title: short heading for the day (3-6 words)
- body: 2-4 sentences, max 600 chars

Tone rules:
- RU: warm, journalistic-light, no formality.
- UZ (Latin): standard literary, NO Cyrillic letters anywhere, no Russianisms.
- EN: friendly editor's voice.

ALSO produce:
- image_brief: 5-8 Russian words for the illustration — anchored in the day's theme.

Return JSON only:
{
  "ru": {"title": "...", "body": "..."},
  "uz": {"title": "...", "body": "..."},
  "en": {"title": "...", "body": "..."},
  "image_brief": "..."
}`;

  return await callHaikuJson<PostContent>(
    prompt, key,
    (p): p is PostContent => {
      if (!p || typeof p !== "object") return false;
      const c = p as PostContent;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        if (typeof c[lang]?.title !== "string" || typeof c[lang]?.body !== "string") return false;
      }
      return typeof c.image_brief === "string";
    },
    { maxTokens: 1800 },
  );
}

// ─── Rendering ────────────────────────────────────────────────────────────

const HEADER: Record<Lang, string> = {
  ru: "📅 **Сегодня в Ташкенте**",
  uz: "📅 **Bugun Toshkentda**",
  en: "📅 **Today in Tashkent**",
};
function buildPostMd(lang: Lang, c: PostContent): string {
  const v = c[lang];
  return [HEADER[lang], "", `**${v.title}**`, "", v.body, "", SUBSCRIBE[lang]].join("\n");
}

// ─── Dedup helper — read recent today snippets from publish log ────────────

function recentTodaySnippets(): string[] {
  try {
    const raw = readFileSync(`${SCRIPTS_DATA}/published-posts.jsonl`, "utf8");
    const cutoff = Date.now() - 7 * 86400_000;
    return raw.split("\n").filter(Boolean)
      .map((l) => { try { return JSON.parse(l); } catch { return null; } })
      .filter((e): e is { rubric: string; ts: string; snippet?: string; lang: string } =>
        !!e && e.rubric === RUBRIC && e.lang === "ru" && new Date(e.ts).getTime() >= cutoff)
      .map((e) => e.snippet ?? "")
      .filter(Boolean);
  } catch { return []; }
}

// ─── Image mood from kind ─────────────────────────────────────────────────

function moodFromKind(k: EntryKind | undefined): ImageMood {
  switch (k) {
    case "holiday": return "celebratory";
    case "memorial": return "memorial";
    case "professional": return "professional";
    case "observance": return "observance";
    case "history": return "history";
    default: return "neutral";
  }
}

// ─── Main ─────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-today starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const todayDate = tashkentIso();

  // 1. Idempotency
  const state = loadDailyState(STATE_FILE);
  if (alreadyPublishedToday(state)) {
    console.log(`Already published on ${todayDate} at ${state.last_published[todayDate]} — skipping. FORCE=1 to re-publish.`);
    return;
  }

  // 2. Late-publish cutoff
  const late = lateStatus({ scheduledHour: SCHEDULED_HOUR });
  if (late === "skip") {
    const msg = `⚠️ tashkent-today: too late to publish today (${tashkentHour()}:00 Tashkent). Cron should have fired at ${SCHEDULED_HOUR}:00. Skipping to avoid clashing with 18:00 digest.`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    markPublishedToday(state, `skipped-late-${new Date().toISOString()}`);
    saveDailyState(STATE_FILE, state);
    return;
  }
  const isLate = late === "late";
  if (isLate) console.log(`⚠️ Running late: ${tashkentHour()}:00 Tashkent (scheduled ${SCHEDULED_HOUR}:00). Will publish + alert.`);

  // 3. Curated lookup
  const curated = curatedEntry();
  console.log(`Today ${todayDate}: ${curated ? `curated kind=${curated.kind}` : "seasonal fallback"}`);

  // 4. Generate
  let content = await generatePost(curated, orKey);
  if (!content) {
    const msg = `❌ tashkent-today: generation failed for ${todayDate}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log(`Generated. Image brief: ${content.image_brief}`);

  // 5. UZ polish
  content.uz = await polishUzbek<"title" | "body">(content.uz, content.ru, orKey);
  console.log("UZ polished");

  // 6. QC
  const qc = qcCheck({
    ru: content.ru, uz: content.uz, en: content.en,
  }, { minBody: 40, maxBody: 1200 });
  if (!qc.ok) {
    const msg = `❌ tashkent-today QC failed for ${todayDate}:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log("QC passed");

  // 7. Dedup
  if (isDuplicate(content.ru.body, recentTodaySnippets(), 0.7)) {
    const msg = `⚠️ tashkent-today: today's draft duplicates a recent post (>70% 3-shingle overlap). Skipping publish.\nDraft: ${content.ru.body.slice(0, 200)}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }

  // 8. Image
  const imagePromise = generateImage({
    theme: content.image_brief,
    mood: moodFromKind(curated?.kind),
    key: orKey,
  });

  // 9. Render
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", content),
    uz: buildPostMd("uz", content),
    en: buildPostMd("en", content),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/today-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  // 10. Publish
  const token = readBotToken();
  const result = await publishAll(token, {
    rubric: RUBRIC,
    md,
    image,
    snippetFor: (lang) => content[lang].body.slice(0, 80),
  });

  // 11. Mark state
  markPublishedToday(state);
  saveDailyState(STATE_FILE, state);

  // 12. Alert on partial failure or late
  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-today partial failure ${todayDate}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  if (isLate && result.failed.length === 0) {
    await notifyAlerts(token, `⏰ tashkent-today published late on ${todayDate} at ${tashkentHour()}:00 Tashkent (scheduled ${SCHEDULED_HOUR}:00). Mac may have been asleep / cron delayed.`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-today done${isLate ? " (LATE)" : ""}`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-today fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
