/**
 * Weekly «🎟 Что в Ташкенте на выходных» rubric — Haiku picks 5-7 best
 * upcoming events from cpr_analytics.db posts of the last 7 days.
 *
 * Schedule: Thursday 17:00 Tashkent (two days before the weekend).
 * Cost: ~$0.05.
 */

import { Database } from "bun:sqlite";
import { CHANNELS, type Lang } from "./lib/channels.ts";
import { ANALYTICS_DB, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { tashkentIso } from "./lib/idempotency.ts";

const RUBRIC = "weekend";

const EVENT_KEYWORDS = [
  "концерт", "выставк", "фестивал", "праздни", "премьер",
  "мероприят", "спектакл", "event", "афиша", "театр",
  "фест", "ярмарк", "перформанс", "лекци", "презентаци",
  "showcase", "kontsert", "festival", "ko'rgazma",
];

interface EventPost {
  id: number; source_name: string; summary: string; url: string | null;
  district: string | null; topic_tags: string | null; published_at: string;
}

function readEventPool(): EventPost[] {
  const db = new Database(ANALYTICS_DB, { readonly: true });
  const wherePieces = EVENT_KEYWORDS.flatMap((k) => {
    const safe = k.replace(/'/g, "''");
    return [`topic_tags LIKE '%${safe}%'`, `summary LIKE '%${safe}%'`];
  }).join(" OR ");
  const rows = db.query<EventPost, []>(`
    SELECT id, source_name, summary, url, district, topic_tags, published_at
    FROM posts
    WHERE is_tashkent_city = 1
      AND published_at >= datetime('now', '-7 day')
      AND summary IS NOT NULL
      AND length(summary) >= 60
      AND sentiment_label IN ('positive', 'neutral')
      AND (${wherePieces})
    ORDER BY id DESC
    LIMIT 60
  `).all();
  db.close();
  return rows;
}

interface PickedEvent {
  source_post_id: number | null;
  ru: { headline: string; body: string };
  uz: { headline: string; body: string };
  en: { headline: string; body: string };
  category: string;
}
interface SelectorOutput {
  events: PickedEvent[];
  intro: { ru: string; uz: string; en: string };
  image_brief: string;
}

const CATEGORIES: { slug: string; emoji: string; label: { ru: string; uz: string; en: string } }[] = [
  { slug: "concert",    emoji: "🎵", label: { ru: "Музыка",    uz: "Musiqa",   en: "Music" } },
  { slug: "exhibition", emoji: "🎨", label: { ru: "Выставки",  uz: "Ko'rgazmalar", en: "Exhibitions" } },
  { slug: "theatre",    emoji: "🎭", label: { ru: "Театр",     uz: "Teatr",    en: "Theatre" } },
  { slug: "festival",   emoji: "🎪", label: { ru: "Фестивали", uz: "Festivallar", en: "Festivals" } },
  { slug: "sport",      emoji: "🏟", label: { ru: "Спорт",     uz: "Sport",    en: "Sport" } },
  { slug: "kids",       emoji: "🧸", label: { ru: "Для детей", uz: "Bolalar uchun", en: "For kids" } },
  { slug: "other",      emoji: "✨", label: { ru: "Ещё",       uz: "Yana",     en: "More" } },
];

async function pickWeekend(pool: EventPost[], key: string): Promise<SelectorOutput | null> {
  const numbered = pool
    .map((p) => `### Post ${p.id} (${p.source_name})\n${p.summary.slice(0, 400)}`)
    .join("\n\n");

  const prompt = `From the candidate posts below, pick the 5-7 best things to do in Tashkent this upcoming weekend (Friday evening through Sunday). Concerts, exhibitions, festivals, theatre, sports, kid-friendly events.

Rules:
- The event must be a real upcoming or current attraction the reader could attend
- Skip events that have already passed (look for date hints in the text)
- Skip pure news about budgets, plans, or announcements without a date/venue
- Diversify across categories (don't pick 5 concerts)

For each pick, produce:
- source_post_id: the post ID
- ru / uz / en: { headline (60-110 chars, exciting), body (1-2 sentences max 240 chars including venue + date/time if known) }
- category: ONE of ${CATEGORIES.map(c => `"${c.slug}"`).join(", ")}

ALSO produce:
- intro: { ru, uz, en } — short opening line for the weekend digest (80-160 chars each), warm tone, no specific event references
- image_brief: 4-8 Russian words capturing the weekend's vibe

Return JSON only:
{
  "events": [ ... ],
  "intro": { "ru": "...", "uz": "...", "en": "..." },
  "image_brief": "..."
}

Candidates:

${numbered}`;

  return await callHaikuJson<SelectorOutput>(
    prompt, key,
    (p): p is SelectorOutput => {
      if (!p || typeof p !== "object") return false;
      const s = p as SelectorOutput;
      return Array.isArray(s.events) && s.events.length > 0
        && !!s.intro && typeof s.intro.ru === "string"
        && typeof s.image_brief === "string";
    },
    { maxTokens: 5000 },
  );
}

const HEADER_BY_LANG: Record<Lang, string> = {
  ru: "🎟 **Что в Ташкенте на выходных**",
  uz: "🎟 **Toshkentda dam olish kunlarida**",
  en: "🎟 **Tashkent this weekend**",
};
const SOURCE_BY_LANG: Record<Lang, string> = {
  ru: "→ подробности", uz: "→ batafsil", en: "→ details",
};
const PREPARED_BY_LANG: Record<Lang, string> = {
  ru: "_Подготовлено Amir AI · CPR Media Lab_",
  uz: "_Amir AI tomonidan tayyorlandi · CPR Media Lab_",
  en: "_Curated by Amir AI · CPR Media Lab_",
};
const SUBSCRIBE_BY_LANG: Record<Lang, string> = {
  ru: "👉 Подпишись: [@TashkentSegodnia](https://t.me/TashkentSegodnia) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews)",
  uz: "👉 Obuna bo'ling: [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  en: "👉 Subscribe: [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
};

function todayRu(): string {
  return new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(new Date());
}

function buildPostMd(lang: Lang, picked: SelectorOutput, pool: EventPost[]): string {
  const lines: string[] = [];
  lines.push(`${HEADER_BY_LANG[lang]} · ${todayRu()}`);
  lines.push("");
  if (picked.intro[lang]) { lines.push(`_${picked.intro[lang]}_`); lines.push(""); }

  const buckets = new Map<string, PickedEvent[]>();
  for (const ev of picked.events) {
    const cat = CATEGORIES.find((c) => c.slug === ev.category) ? ev.category : "other";
    if (!buckets.has(cat)) buckets.set(cat, []);
    buckets.get(cat)!.push(ev);
  }
  for (const c of CATEGORIES) {
    const items = buckets.get(c.slug);
    if (!items || items.length === 0) continue;
    lines.push(`${c.emoji} **${c.label[lang]}**`);
    lines.push("");
    for (const ev of items) {
      const post = ev.source_post_id != null ? pool.find((p) => p.id === ev.source_post_id) : null;
      const district = post?.district ? ` · ${post.district}` : "";
      const local = ev[lang];
      lines.push(`**${local.headline}**`);
      if (local.body) { lines.push(""); lines.push(local.body); }
      if (post?.url) {
        lines.push("");
        lines.push(`[${SOURCE_BY_LANG[lang]}](${post.url}) · _${post.source_name}_${district}`);
      }
      lines.push("");
    }
  }
  lines.push(PREPARED_BY_LANG[lang]);
  lines.push("");
  lines.push(SUBSCRIBE_BY_LANG[lang]);
  return lines.join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-weekend starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const pool = readEventPool();
  console.log(`Pool: ${pool.length} event-tagged posts from last 7 days`);
  if (pool.length < 5) {
    const msg = `ℹ️ tashkent-weekend: pool too small (${pool.length}) — skipping today's weekend digest`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }

  const picked = await pickWeekend(pool, orKey);
  if (!picked) {
    const msg = `❌ tashkent-weekend: selector failed`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log(`Selected ${picked.events.length} events. Image brief: ${picked.image_brief}`);

  // Weekend events often reference Russian-named venues/artists; allow 3%.
  const qc = qcCheck({
    ru: { body: picked.intro.ru + " " + picked.events.map((e) => e.ru.headline + " " + e.ru.body).join(" ") },
    uz: { body: picked.intro.uz + " " + picked.events.map((e) => e.uz.headline + " " + e.uz.body).join(" ") },
    en: { body: picked.intro.en + " " + picked.events.map((e) => e.en.headline + " " + e.en.body).join(" ") },
  }, { minBody: 100, maxBody: 6000, uzCyrillicTolerance: 0.03 });
  if (!qc.ok) {
    const msg = `❌ tashkent-weekend QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({ theme: picked.image_brief, mood: "celebratory", key: orKey });
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", picked, pool),
    uz: buildPostMd("uz", picked, pool),
    en: buildPostMd("en", picked, pool),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/weekend-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-weekend partial failure ${tashkentIso()}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-weekend done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-weekend fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
