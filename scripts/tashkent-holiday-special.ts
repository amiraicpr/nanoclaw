/**
 * Holiday-special daily check + celebratory post for the 3 Tashkent channels.
 *
 * Fires 07:30 Tashkent every day, 30 min before the regular morning post. If
 * today's MM-DD in `tashkent-on-this-day.json` is `kind: "holiday"`, generates
 * an expanded warm celebratory post (greeting + 3-5 sentence body + 3-5 city
 * tips), illustrates it (mood=celebratory), and publishes to all 3 channels.
 *
 * If today is NOT a holiday, exits 0 silently (the normal morning + today
 * cards still run at 08:00 + 09:00 unchanged).
 *
 * Reliability is delegated to `scripts/lib/*`:
 *   - idempotency (cron firing twice doesn't double-publish)
 *   - QC (light, with elevated UZ Cyrillic tolerance for holiday names)
 *   - publish retry + partial-failure tolerance
 *   - alerts on fatal/partial failure
 *
 * Editorial line (see groups/tashkent-smm/CLAUDE.local.md):
 *   - Joy-first, warm, secular (no religious agitation).
 *   - No invented facts — anchor on the curated RU/UZ/EN body in
 *     `tashkent-on-this-day.json`. Tips can be culturally common
 *     (flowers on 8 марта, palov on Navruz) but no specific-event names.
 *
 * Testing:
 *   DRY_RUN=1 bun run scripts/tashkent-holiday-special.ts                  # today
 *   DRY_RUN=1 bun run scripts/tashkent-holiday-special.ts --simulate-date 03-21  # Navruz
 *   FORCE=1 DRY_RUN=1 ... --simulate-date 09-01                             # bypass idempotency
 */

import { readFileSync } from "node:fs";
import { CHANNELS, SUBSCRIBE, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson, polishUzbek } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { loadDailyState, saveDailyState, alreadyPublishedToday, markPublishedToday, tashkentIso } from "./lib/idempotency.ts";

const RUBRIC = "holiday-special";
const STATE_FILE = "tashkent-holiday-special-state.json";

// ─── CLI: --simulate-date MM-DD ────────────────────────────────────────────

function parseSimulatedMmDd(): string | null {
  const idx = process.argv.indexOf("--simulate-date");
  if (idx === -1 || idx + 1 >= process.argv.length) return null;
  const v = process.argv[idx + 1];
  if (!/^\d{2}-\d{2}$/.test(v)) {
    console.error(`--simulate-date expects MM-DD format, got: ${v}`);
    process.exit(2);
  }
  return v;
}

// ─── Curated entry lookup ──────────────────────────────────────────────────

type EntryKind = "holiday" | "history" | "memorial" | "professional" | "observance";
interface CuratedEntry { ru: string; uz: string; en: string; kind?: EntryKind; year?: number }

function curatedEntry(mmDdOverride: string | null): CuratedEntry | null {
  const todayKey = mmDdOverride ?? tashkentIso().slice(5);
  try {
    const data = JSON.parse(readFileSync(`${SCRIPTS_DATA}/tashkent-on-this-day.json`, "utf8"));
    const entry = data[todayKey];
    if (entry?.ru && entry?.uz && entry?.en) {
      return { ru: entry.ru, uz: entry.uz, en: entry.en, kind: entry.kind, year: entry.year };
    }
  } catch (e) {
    console.error(`Failed to read tashkent-on-this-day.json: ${e instanceof Error ? e.message : e}`);
  }
  return null;
}

// ─── Content generation ────────────────────────────────────────────────────

interface SpecialPost {
  ru: { greeting: string; body: string; tips: string[] };
  uz: { greeting: string; body: string; tips: string[] };
  en: { greeting: string; body: string; tips: string[] };
  image_brief: string;
}

async function generateSpecial(curated: CuratedEntry, key: string): Promise<SpecialPost | null> {
  const today = new Date();
  const monthDayRu = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(today);

  const prompt = `You are writing a "Holiday Special" celebratory post for three sibling Tashkent Telegram channels (RU/UZ-Latin/EN). Today is ${monthDayRu} — a holiday.

Use the VERIFIED holiday description below as your anchor. DO NOT invent facts, dates, names, or specific events. Light polish for register is OK. The body must explain the holiday in Tashkent's city context — what it means here, how people feel about it, the local atmosphere.

VERIFIED holiday description (each language):
  RU: «${curated.ru}»
  UZ: «${curated.uz}»
  EN: «${curated.en}»

For EACH language (ru / uz / en) produce:
- greeting: 1 short warm congratulatory sentence (max 100 chars). Examples of register: «С праздником, дорогие ташкентцы!» / «Bayram bilan, aziz toshkentliklar!» / «Happy holiday, dear Tashkent!»
- body: 3-5 sentences (max 700 chars) explaining the holiday in the city's context. Use the verified description as anchor — restate the same facts in a warmer narrative voice.
- tips: array of 3-5 short string recommendations for what to do in Tashkent today — visiting a place, traditional food, family activity, music, etc. Each tip is one sentence (max 150 chars). Tips should be culturally common and tasteful (e.g. plov on Navruz, flowers on 8 March, walk in a park) — NEVER name specific events, named individuals, addresses, or businesses you can't verify. Generic Tashkent locations like «Бродвей», «парк Навои», «площадь Мустакиллик», «Чорсу», «Старый город» are OK.

ALSO produce:
- image_brief: 5-8 Russian words for the illustration — anchored in the day's theme. Warm, celebratory, secular.

Tone rules:
- RU: warm, festive, no formality, no officialese.
- UZ (Latin): standard literary Uzbek, Latin script ONLY (no Cyrillic), no Russianisms. Holiday name in Uzbek (Navro'z, Mustaqillik kuni, etc.) is fine.
- EN: friendly editor's voice.
- ALL: secular (no religious agitation), joy-first. Avoid the words «mosque/мечеть/masjid», «namaz», «hijab», «minaret/минарет», «купол/dome».

Return JSON only:
{
  "ru": {"greeting":"...","body":"...","tips":["...","...","..."]},
  "uz": {"greeting":"...","body":"...","tips":["...","...","..."]},
  "en": {"greeting":"...","body":"...","tips":["...","...","..."]},
  "image_brief": "..."
}`;

  return await callHaikuJson<SpecialPost>(
    prompt, key,
    (p): p is SpecialPost => {
      if (!p || typeof p !== "object") return false;
      const c = p as SpecialPost;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        const v = c[lang];
        if (!v || typeof v !== "object") return false;
        if (typeof v.greeting !== "string" || typeof v.body !== "string") return false;
        if (!Array.isArray(v.tips) || v.tips.length < 3 || v.tips.length > 5) return false;
        if (!v.tips.every((t) => typeof t === "string" && t.trim().length > 0)) return false;
      }
      return typeof c.image_brief === "string";
    },
    { maxTokens: 2400 },
  );
}

// ─── Rendering ─────────────────────────────────────────────────────────────

const HEADER: Record<Lang, string> = {
  ru: "🎉 **С праздником!**",
  uz: "🎉 **Bayram bilan!**",
  en: "🎉 **Happy holiday!**",
};
const TIPS_HEADER: Record<Lang, string> = {
  ru: "**Чем заняться сегодня в Ташкенте**",
  uz: "**Bugun Toshkentda nima qilish mumkin**",
  en: "**What to do in Tashkent today**",
};

function buildPostMd(lang: Lang, c: SpecialPost): string {
  const v = c[lang];
  const tipLines = v.tips.map((t) => `• ${t}`).join("\n");
  return [
    HEADER[lang],
    "",
    v.greeting,
    "",
    v.body,
    "",
    TIPS_HEADER[lang],
    tipLines,
    "",
    SUBSCRIBE[lang],
  ].join("\n");
}

// ─── Main ──────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-holiday-special starting`);

  const simulated = parseSimulatedMmDd();
  if (simulated) console.log(`(simulate-date) using MM-DD=${simulated}`);

  // 1. Holiday check FIRST — if not a holiday, exit silently.
  const curated = curatedEntry(simulated);
  if (!curated || curated.kind !== "holiday") {
    const todayKey = simulated ?? tashkentIso().slice(5);
    console.log(`Today (${todayKey}) is not a holiday day, skipping. (curated kind=${curated?.kind ?? "none"})`);
    return;
  }
  console.log(`Holiday found: ${simulated ?? tashkentIso().slice(5)} — proceeding.`);

  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const todayDate = tashkentIso();

  // 2. Idempotency
  const state = loadDailyState(STATE_FILE);
  if (alreadyPublishedToday(state)) {
    console.log(`Already published on ${todayDate} at ${state.last_published[todayDate]} — skipping. FORCE=1 to re-publish.`);
    return;
  }

  // 3. Generate
  let content = await generateSpecial(curated, orKey);
  if (!content) {
    const msg = `❌ tashkent-holiday-special: generation failed for ${todayDate}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log(`Generated. Image brief: ${content.image_brief}`);

  // 4. UZ polish — apply to greeting + body (tips skipped: short cultural phrases
  //    rarely benefit from a second pass and the join/split adds risk).
  const uzPolished = await polishUzbek<"greeting" | "body">(
    { greeting: content.uz.greeting, body: content.uz.body },
    { greeting: content.ru.greeting, body: content.ru.body },
    orKey,
  );
  content.uz.greeting = uzPolished.greeting;
  content.uz.body = uzPolished.body;
  console.log("UZ polished");

  // 5. QC — elevated UZ tolerance (0.05) because holiday names (Навруз/Navro'z,
  //    Мустакиллик) and the warm Russian-origin phrases may leak into tips.
  //    Use a combined body+tips string per language so length checks include tips.
  const qcContent: Record<Lang, { title?: string; body: string }> = {
    ru: { body: `${content.ru.greeting}\n${content.ru.body}\n${content.ru.tips.join("\n")}` },
    uz: { body: `${content.uz.greeting}\n${content.uz.body}\n${content.uz.tips.join("\n")}` },
    en: { body: `${content.en.greeting}\n${content.en.body}\n${content.en.tips.join("\n")}` },
  };
  const qc = qcCheck(qcContent, { minBody: 80, maxBody: 2400, uzCyrillicTolerance: 0.05 });
  if (!qc.ok) {
    const msg = `❌ tashkent-holiday-special QC failed for ${todayDate}:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log("QC passed");

  // 6. Image (celebratory mood — holidays always feel celebratory in this rubric)
  const imagePromise = generateImage({
    theme: content.image_brief,
    mood: "celebratory",
    key: orKey,
  });

  // 7. Render
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", content),
    uz: buildPostMd("uz", content),
    en: buildPostMd("en", content),
  };

  // Length guard — keep single Telegram message (4096 cap)
  for (const lang of ["ru", "uz", "en"] as Lang[]) {
    if (md[lang].length > 4096) {
      const msg = `❌ tashkent-holiday-special: ${lang} post too long (${md[lang].length} > 4096) for ${todayDate}`;
      console.error(msg);
      if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
      process.exit(1);
    }
  }

  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} (${md[ch.lang].length} chars) ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/holiday-special-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  // 8. Publish
  const token = readBotToken();
  const result = await publishAll(token, {
    rubric: RUBRIC,
    md,
    image,
    snippetFor: (lang) => content[lang].greeting.slice(0, 80),
  });

  // 9. Mark state
  markPublishedToday(state);
  saveDailyState(STATE_FILE, state);

  // 10. Alert on partial failure
  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-holiday-special partial failure ${todayDate}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-holiday-special done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-holiday-special fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
