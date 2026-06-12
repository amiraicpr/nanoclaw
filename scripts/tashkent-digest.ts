/**
 * Tashkent daily news digest — host-side cron, RU-only (Phase 1).
 *
 * v2 changes after first-publish feedback:
 *   - Use Russian summary (not the original title) for the headline,
 *     because many source titles arrive in Uzbek.
 *   - Each story renders as a clickable [→ Read in source] link back
 *     to the original Telegram/web post.
 *   - Source classification: prioritize bloggers + independent news,
 *     deprioritize official hokimiyat channels (тумани/хокимлиги/
 *     mahallalari) — the aggregator's value is "what people are
 *     saying," not "what the city published."
 *   - Deduplicate: if two posts share the same first ~80 chars of
 *     summary they cover the same event; keep the most blogger-leaning.
 *
 * Schedule: launchd com.cpr.tashkent-digest, 13:00 UTC = 18:00 Tashkent.
 */

import { Database } from "bun:sqlite";
import { CHANNELS as LIB_CHANNELS, type Lang as LibLang } from "./lib/channels.ts";
import { ANALYTICS_DB, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { loadDailyState, saveDailyState, alreadyPublishedToday, markPublishedToday, tashkentIso } from "./lib/idempotency.ts";

// ─── Config ────────────────────────────────────────────────────────────────

const RUBRIC = "digest";
const STATE_FILE = "tashkent-digest-state.json";
const DB_PATH = ANALYTICS_DB;
const MIN_POSTS_FOR_DIGEST = 10;
const STORIES_TO_PUBLISH = 6;
const HUMANIZER_MODEL = "anthropic/claude-haiku-4.5";

// Sources whose name matches any of these → "official" tier (deprioritized).
const OFFICIAL_PATTERNS = [
  /tumani/i,
  /hokim/i,
  /mahalla/i,
  /район/i,
  /tuman/i,
  /district/i,
];

// Sources matching these → "news" tier (medium priority).
const NEWS_PATTERNS = [
  /spot\.uz/i,
  /podrobno/i,
  /gazeta\.uz/i,
  /kun\.uz/i,
  /daryo/i,
  /uznews/i,
  /xs\.uz/i,
];

// ─── Helpers ───────────────────────────────────────────────────────────────

/**
 * Polishes each story's headline + body. Original `summary` text comes
 * from the Haiku sentiment analyzer and reads like an analytics
 * abstract — short, factual, sometimes clipped. We do a single Haiku
 * call here to rewrite each story in publication-quality Russian while
 * preserving every fact and not lengthening past the original.
 *
 * Returns a parallel array — same length, same order — so we can drop
 * straight back into the rendering loop. If the API call fails for any
 * reason we fall through to the originals; better to ship raw than to
 * skip the digest.
 */
type Lang = "ru" | "uz" | "en";

interface LocalisedText {
  headline: string;
  body: string;
}
interface Story {
  // Raw initial draft (from DB summary, English-style headline extraction)
  headline: string;
  body: string;
  rubric?: string;
  // Localised versions filled by humanizer
  ru?: LocalisedText;
  uz?: LocalisedText;
  en?: LocalisedText;
}

interface HumanizerOutput {
  stories: Story[];
  quote_of_day: { ru: string; uz: string; en: string };
  image_theme: string;
}

// Local CHANNELS — re-exports lib/channels with labels (digest happens to log them).
const CHANNELS: { lang: Lang; chatId: string; username: string; label: string }[] = LIB_CHANNELS.map((c) => ({
  ...c,
  label: c.lang === "ru" ? "Ташкент Сегодня (RU)" : c.lang === "uz" ? "Toshkent Bugun (UZ)" : "Tashkent Today (EN)",
}));

/**
 * Rubric taxonomy. The humanizer assigns each story exactly one of
 * these slugs; the renderer groups by rubric. Order here is the display
 * order in the post (most uplifting first, safety-warning at the end).
 */
const RUBRICS: {
  slug: string;
  emoji: string;
  label: { ru: string; uz: string; en: string };
}[] = [
  { slug: "new",         emoji: "🆕", label: { ru: "Новое",            uz: "Yangi",                en: "New" } },
  { slug: "improved",    emoji: "✨", label: { ru: "Стало лучше",      uz: "Yaxshilandi",          en: "Improved" } },
  { slug: "achievement", emoji: "🏆", label: { ru: "Достижения",       uz: "Yutuqlar",             en: "Achievements" } },
  { slug: "events",      emoji: "🎭", label: { ru: "Афиша и события",  uz: "Afisha va tadbirlar",  en: "Events & happenings" } },
  { slug: "good_deeds",  emoji: "🤝", label: { ru: "Добрые дела",      uz: "Yaxshi ishlar",        en: "Good deeds" } },
  { slug: "safety",      emoji: "⚠️", label: { ru: "Будьте осторожны", uz: "Ehtiyot bo'ling",      en: "Stay safe" } },
];

const COPY: Record<Lang, {
  header: string;
  source: string;
  stats: (n: number, s: number) => string;
  prepared: string;
  subscribe: string;
}> = {
  ru: {
    header: "✨ **Что радовало сегодня в Ташкенте**",
    source: "→ читать в источнике",
    stats: (n, s) => `📊 ${n} постов проанализировано · ${s} источников`,
    prepared: "_Подготовлено Amir AI · CPR Media Lab_",
    subscribe: "👉 Подпишись: [@TashkentSegodnia](https://t.me/TashkentSegodnia) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews)",
  },
  uz: {
    header: "✨ **Bugun Toshkentni nimalar quvontirdi**",
    source: "→ manbada o'qing",
    stats: (n, s) => `📊 ${n} ta post tahlil qilindi · ${s} ta manba`,
    prepared: "_Amir AI tomonidan tayyorlandi · CPR Media Lab_",
    subscribe: "👉 Obuna bo'ling: [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  },
  en: {
    header: "✨ **What made Tashkent smile today**",
    source: "→ read at source",
    stats: (n, s) => `📊 ${n} posts analyzed · ${s} sources`,
    prepared: "_Curated by Amir AI · CPR Media Lab_",
    subscribe: "👉 Subscribe: [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  },
};

async function humanize(stories: Story[], key: string): Promise<HumanizerOutput> {
  const numbered = stories
    .map((s, i) => `### Story ${i + 1}\nHEADLINE: ${s.headline}\nBODY: ${s.body}`)
    .join("\n\n");

  const rubricList = RUBRICS.map((r) => `- "${r.slug}" — ${r.label}`).join("\n");

  const prompt = `You will prepare ${stories.length} news-digest stories for publication in three sibling Telegram channels about Tashkent — Russian, Uzbek (Latin script), and English. Same content, three languages.

Editorial mission: bring readers JOY about their city. Show what's new, what got better, what people achieved, what events to enjoy, what kindness happened. Warm-curious tone, not bureaucratic. Lead with emotion or the most interesting concrete fact.

For EACH story produce:
- ru: { headline, body }  — Russian master version
- uz: { headline, body }  — Uzbek Latin (Toshkent, Chilonzor, Yakkasaroy)
- en: { headline, body }  — English (Tashkent, Chilanzar, Yakkasaray)
- rubric: ONE of: ${RUBRICS.map((r) => `"${r.slug}"`).join(", ")}

Rules per language version:
- Russian: natural journalistic, no bureaucratic clichés.
- Uzbek (Latin): standard literary Uzbek, no Russianisms.
- English: idiomatic news English, transliterate place names.

Headline rules (apply to ALL languages):
- 60-110 chars, complete sentence, NO ellipsis.
- Lead with the most exciting/uplifting concrete fact.

Body rules:
- 1-2 sentences, max 240 chars per language version. Don't restate the headline.
- Keep every concrete fact (numbers, names, dates, addresses, school numbers).
- Don't add info that wasn't in the input.

Rubric guidance:
- "new" — newly opened/launched/built/arrived
- "improved" — got better, renovated, modernized, greened up
- "achievement" — won, awarded, record, recognition
- "events" — concerts, exhibitions, festivals, sports, openings to attend
- "good_deeds" — kindness, volunteering, mutual help, community initiatives
- "safety" — ONLY large-scale safety warnings (road closures, weather, infrastructure affecting many). Frame as PSA. Skip individual crime/incidents.

ALSO produce at top level:
- quote_of_day: { ru, uz, en }  — short warm wish for today's readers, 80-160 chars each, tied to today's mood. Don't reference specific stories. Editor's column tone.
- image_theme: 3-6 Russian words capturing the day's themes (used to brief an image generator only — never displayed).

Return JSON only, no prose:
{
  "stories": [ { "ru": {...}, "uz": {...}, "en": {...}, "rubric": "..." }, ... ],
  "quote_of_day": { "ru": "...", "uz": "...", "en": "..." },
  "image_theme": "..."
}

Stories to process:

${numbered}`;

  try {
    const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${key}`,
        "Content-Type": "application/json",
        "HTTP-Referer": "https://plane.cprmedia.org",
        "X-Title": "Tashkent Today digest humanizer",
      },
      body: JSON.stringify({
        model: HUMANIZER_MODEL,
        max_tokens: 6000,
        messages: [{ role: "user", content: prompt }],
        response_format: { type: "json_object" },
      }),
    });
    if (!res.ok) {
      console.error("Humanizer HTTP", res.status, await res.text());
      return stories;
    }
    const body = await res.json();
    let text = body.choices?.[0]?.message?.content ?? "";
    text = text.trim()
      .replace(/^```(?:json)?\s*/i, "")
      .replace(/```\s*$/g, "")
      .trim();
    const parsed = JSON.parse(text);
    const arr: any[] = Array.isArray(parsed.stories) ? parsed.stories : [];
    if (!Array.isArray(arr) || arr.length !== stories.length) {
      console.error("Humanizer returned wrong shape:", text.slice(0, 200));
      return { stories, quote_of_day: { ru: "", uz: "", en: "" }, image_theme: "" };
    }
    const pick = (o: any, fallback: LocalisedText): LocalisedText => ({
      headline: typeof o?.headline === "string" ? o.headline : fallback.headline,
      body: typeof o?.body === "string" ? o.body : fallback.body,
    });
    return {
      stories: arr.map((s: any, i) => ({
        ...stories[i],
        rubric: typeof s.rubric === "string" ? s.rubric : undefined,
        ru: pick(s.ru, { headline: stories[i].headline, body: stories[i].body }),
        uz: pick(s.uz, { headline: stories[i].headline, body: stories[i].body }),
        en: pick(s.en, { headline: stories[i].headline, body: stories[i].body }),
      })),
      quote_of_day: {
        ru: parsed.quote_of_day?.ru ?? "",
        uz: parsed.quote_of_day?.uz ?? "",
        en: parsed.quote_of_day?.en ?? "",
      },
      image_theme: typeof parsed.image_theme === "string" ? parsed.image_theme : "",
    };
  } catch (err) {
    console.error("Humanizer threw:", err);
    return { stories, quote_of_day: { ru: "", uz: "", en: "" }, image_theme: "" };
  }
}

const CYRILLIC_RE = /[Ѐ-ӿ]/;

/**
 * QC pass: after humanizer produces UZ versions, any leftover Cyrillic
 * letters indicate the model leaked Russian. Send those snippets back
 * for a clean Uzbek-Latin rewrite. Mutates `humanized` in place.
 */
async function fixUzCyrillicLeaks(out: HumanizerOutput, key: string): Promise<void> {
  const problems: { idx: number; original: LocalisedText }[] = [];
  out.stories.forEach((s, i) => {
    const uz = s.uz;
    if (!uz) return;
    if (CYRILLIC_RE.test(uz.headline) || CYRILLIC_RE.test(uz.body)) {
      problems.push({ idx: i, original: uz });
    }
  });
  const quoteHasCyrillic = !!out.quote_of_day.uz && CYRILLIC_RE.test(out.quote_of_day.uz);
  if (problems.length === 0 && !quoteHasCyrillic) return;

  console.log(`UZ Cyrillic-leak QC: fixing ${problems.length} stories${quoteHasCyrillic ? " + quote" : ""}`);

  const numbered = problems
    .map((p, n) => `### Item ${n + 1}\nHEADLINE: ${p.original.headline}\nBODY: ${p.original.body}`)
    .join("\n\n");
  const quoteBlock = quoteHasCyrillic
    ? `\n\n### Quote\nQUOTE: ${out.quote_of_day.uz}`
    : "";

  const prompt = `These Uzbek (Latin script) texts contain Cyrillic leaks — letters or whole words that ended up in Russian Cyrillic when they should be in Latin Uzbek. Rewrite ONLY the Uzbek versions, keeping every fact, in proper standard literary Uzbek (Latin script). Don't translate place names away from Uzbek — Toshkent, Chilonzor, Yakkasaroy.

Return JSON only:
{
  "items": [ { "headline": "...", "body": "..." }, ... ]${quoteHasCyrillic ? ',\n  "quote": "..."' : ""}
}

Items to fix:

${numbered}${quoteBlock}`;

  try {
    const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        model: HUMANIZER_MODEL,
        max_tokens: 2000,
        messages: [{ role: "user", content: prompt }],
        response_format: { type: "json_object" },
      }),
    });
    if (!res.ok) {
      console.error("UZ QC HTTP", res.status);
      return;
    }
    const body = await res.json();
    let text = (body.choices?.[0]?.message?.content ?? "").trim()
      .replace(/^```(?:json)?\s*/i, "")
      .replace(/```\s*$/g, "")
      .trim();
    const parsed = JSON.parse(text);
    const items = Array.isArray(parsed.items) ? parsed.items : [];
    if (items.length === problems.length) {
      problems.forEach((p, n) => {
        const fixed = items[n];
        if (typeof fixed?.headline === "string") p.original.headline = fixed.headline;
        if (typeof fixed?.body === "string") p.original.body = fixed.body;
      });
    }
    if (quoteHasCyrillic && typeof parsed.quote === "string") {
      out.quote_of_day.uz = parsed.quote;
    }
  } catch (err) {
    console.error("UZ QC threw:", err);
  }
}

/**
 * Generate the daily Tashkent illustration via Gemini Nano Banana. The
 * model is briefed with the day's theme so the visual reflects the
 * stories. Returns a Buffer with PNG bytes, or null on failure (we still
 * publish text-only — better than skipping the digest).
 */
async function generateDailyImage(theme: string, key: string): Promise<Buffer | null> {
  const safeTheme = theme.replace(/[\n"\\]/g, " ").slice(0, 200);
  const prompt = `Generate a Telegram channel post illustration about Tashkent, Uzbekistan, in postcard / magazine-cover style.

Day's theme (informed by today's news): ${safeTheme || "warm, hopeful day in modern Tashkent"}

Composition: stylized illustration of modern Tashkent — Tashkent City glass-and-steel towers, the Tashkent TV Tower silhouette, the Charvak mountains as distant backdrop, warm rising or setting sun with sunburst rays. Include scene elements that resonate with the day's theme (people, parks, cultural objects, daily life) — interpret loosely, weave into the cityscape.

Style: vintage Soviet-modernist tourism poster meets modern editorial illustration. Flat geometric shapes, clean lines, warm coral-orange sky, deep teal-blue towers, cream and accent colors. Cozy, welcoming, optimistic mood.

CRITICAL: secular, no mosques, no domes, no minarets, no religious symbols (Uzbekistan is a secular modern state). No text overlays, no watermarks, no logos — pure illustration.

Wide composition (16:9 or 4:3 horizontal preferred) suitable as a hero image at the top of a Telegram channel post.`;

  try {
    const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${key}`,
        "Content-Type": "application/json",
        "HTTP-Referer": "https://plane.cprmedia.org",
        "X-Title": "Tashkent Today daily image",
      },
      body: JSON.stringify({
        model: "google/gemini-2.5-flash-image",
        modalities: ["text", "image"],
        messages: [{ role: "user", content: prompt }],
      }),
    });
    if (!res.ok) {
      console.error("Image gen HTTP", res.status, (await res.text()).slice(0, 200));
      return null;
    }
    const body = await res.json();
    const dataUrl = body.choices?.[0]?.message?.images?.[0]?.image_url?.url;
    if (typeof dataUrl !== "string" || !dataUrl.startsWith("data:")) {
      console.error("Image gen returned no image");
      return null;
    }
    const base64 = dataUrl.replace(/^data:image\/[^;]*;base64,/, "");
    return Buffer.from(base64, "base64");
  } catch (err) {
    console.error("Image gen threw:", err);
    return null;
  }
}

interface PostRow {
  id: number;
  source_name: string;
  source_type: string;
  title: string | null;
  summary: string | null;
  url: string | null;
  published_at: string;
  sentiment_label: string | null;
  district: string | null;
  topic_tags: string | null;
}

function readPosts(): PostRow[] {
  const db = new Database(DB_PATH, { readonly: true });
  const rows = db
    .query<PostRow, []>(`
      SELECT id, source_name, source_type, title, summary, url,
             published_at, sentiment_label, district, topic_tags
      FROM posts
      WHERE is_tashkent_city = 1
        AND published_at >= datetime('now', '-1 day')
        AND summary IS NOT NULL
        AND length(summary) >= 40
      ORDER BY id DESC
      LIMIT 250
    `)
    .all();
  db.close();
  return rows;
}

function classifySource(name: string): "official" | "news" | "blogger" {
  if (OFFICIAL_PATTERNS.some((p) => p.test(name))) return "official";
  if (NEWS_PATTERNS.some((p) => p.test(name))) return "news";
  return "blogger";
}

function primaryTag(post: PostRow): string {
  if (!post.topic_tags) return "other";
  try {
    const tags = JSON.parse(post.topic_tags) as string[];
    return (tags[0] ?? "other").toLowerCase().trim();
  } catch {
    return "other";
  }
}

/**
 * Dedupe by 4-word shingle overlap: two posts whose summaries share
 * any of their first five 4-word shingles are the same event. Keep
 * the most blogger-leaning version. Plain prefix-matching missed
 * pairs like "В школе №25 прошла акция…" / "В школе №25 состоялась
 * ярмарка…" — same event, different lede verbs.
 */
function shingles(text: string, n = 3, take = 8): string[] {
  const words = text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter((w) => w.length > 2);
  const out: string[] = [];
  for (let i = 0; i + n <= words.length && out.length < take; i++) {
    out.push(words.slice(i, i + n).join(" "));
  }
  return out;
}

function dedupe(posts: PostRow[]): PostRow[] {
  const tierRank: Record<string, number> = { blogger: 0, news: 1, official: 2 };
  const seenShingles = new Map<string, PostRow>();
  const winners: PostRow[] = [];

  function shouldReplace(a: PostRow, b: PostRow): boolean {
    const aTier = tierRank[classifySource(a.source_name)];
    const bTier = tierRank[classifySource(b.source_name)];
    if (bTier !== aTier) return bTier < aTier;
    return b.id > a.id;
  }

  for (const p of posts) {
    const sh = shingles(p.summary ?? "");
    let dupeOf: PostRow | null = null;
    for (const s of sh) {
      const hit = seenShingles.get(s);
      if (hit) {
        dupeOf = hit;
        break;
      }
    }
    if (dupeOf) {
      if (shouldReplace(dupeOf, p)) {
        const idx = winners.indexOf(dupeOf);
        if (idx >= 0) winners[idx] = p;
        for (const s of shingles(dupeOf.summary ?? "")) seenShingles.set(s, p);
        for (const s of sh) seenShingles.set(s, p);
      }
    } else {
      winners.push(p);
      for (const s of sh) seenShingles.set(s, p);
    }
  }
  return winners;
}

/**
 * Score posts for the editorial line Shakhruz set: «what's making
 * Tashkent better — opportunities, joys, infrastructure, culture». Lift
 * positive and constructive stories, suppress individual-incident
 * negativity. Negative is still allowed when it points at a systemic
 * issue (no district = city-wide, or infrastructure/policy topic).
 */
const POSITIVE_TOPIC_PATTERNS = [
  /образован/i, /культур/i, /спорт/i, /искусств/i, /благоустройств/i,
  /метро/i, /парк/i, /сквер/i, /набережн/i, /развит/i, /открыт/i,
  /модерниз/i, /инвестиц/i, /стартап/i, /фестивал/i, /волонт/i, /проект/i,
  /архитектур/i, /зелён/i, /экономик/i,
];
const NEGATIVE_INDIVIDUAL_PATTERNS = [
  /домогательств/i, /задержан/i, /мошенн/i, /кража/i, /избиен/i,
  /избил/i, /поругал/i, /учитель/i, /школьник/i, /ребёнок/i,
  /преступн/i, /приговор/i, /осуждён/i, /суд /i, /арест/i,
];
const SYSTEMIC_NEGATIVE_PATTERNS = [
  /обвал/i, /отключен/i, /авари/i, /протест/i, /затоплен/i, /мораторий/i,
  /дефицит/i, /кризис/i, /тариф/i, /ЖКХ/i, /инфраструктур/i,
];

function score(p: PostRow): number {
  let s = 0;
  const tier = classifySource(p.source_name);
  if (tier === "blogger") s += 25;
  else if (tier === "news") s += 15;
  else s += 5; // official

  const text = ((p.summary ?? "") + " " + (p.title ?? "")).toLowerCase();
  const tag = primaryTag(p);

  // Mission: bring joy. Hard cut on personal-incident negative.
  if (p.sentiment_label === "positive") s += 50;
  else if (p.sentiment_label === "neutral") s += 15;
  else if (p.sentiment_label === "negative") {
    const systemic = SYSTEMIC_NEGATIVE_PATTERNS.some((r) => r.test(text));
    const individualIncident = NEGATIVE_INDIVIDUAL_PATTERNS.some((r) => r.test(text));
    if (individualIncident) return -999; // never publish small crime/scandal
    if (systemic) s += 5; // keep large-scale safety events for PSA framing
    else return -999; // generic negative — skip
  }

  if (POSITIVE_TOPIC_PATTERNS.some((r) => r.test(text) || r.test(tag))) s += 10;

  if ((p.summary?.length ?? 0) > 200) s += 5;
  if (p.district) s += 2;
  s += (p.id % 1000) / 1000; // slight recency bias
  return s;
}

/**
 * Curation: dedupe, score, then walk down picking the best while
 * limiting any single primary tag to 2 stories and any single source to 1.
 */
function curate(posts: PostRow[]): PostRow[] {
  const sorted = [...dedupe(posts)]
    .filter((p) => score(p) > -100) // drop hard-rejected
    .sort((a, b) => score(b) - score(a));
  const tagCount = new Map<string, number>();
  const sourceSeen = new Set<string>();
  const picked: PostRow[] = [];
  for (const p of sorted) {
    if (picked.length >= STORIES_TO_PUBLISH) break;
    const tag = primaryTag(p);
    if ((tagCount.get(tag) ?? 0) >= 2) continue;
    if (sourceSeen.has(p.source_name)) continue;
    picked.push(p);
    tagCount.set(tag, (tagCount.get(tag) ?? 0) + 1);
    sourceSeen.add(p.source_name);
  }
  return picked;
}

function todayDateRu(): string {
  const d = new Date();
  return new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    timeZone: "Asia/Tashkent",
  }).format(d);
}

const sentimentEmoji: Record<string, string> = {
  positive: "🟢",
  negative: "🔴",
  neutral: "⚪",
};

/**
 * Pull a Russian headline from the summary. Prefer the first sentence;
 * if it's too long, cut at a word boundary near 90 chars. The source
 * title is often in Uzbek so we don't use it.
 */
function headlineFromSummary(summary: string): string {
  const cleaned = summary.trim().replace(/\s+/g, " ");
  const firstSentence = cleaned.match(/^[^.!?]{20,140}[.!?]/)?.[0];
  if (firstSentence) return firstSentence.replace(/[.!?]$/, "").trim();
  // No clean sentence — cut at last space before char 95
  if (cleaned.length <= 95) return cleaned;
  const cut = cleaned.lastIndexOf(" ", 95);
  return cleaned.slice(0, cut > 40 ? cut : 95).trim() + "…";
}

function bodyFromSummary(summary: string, headline: string): string {
  const cleaned = summary.trim().replace(/\s+/g, " ");
  const headBare = headline.replace(/…$/, "").trim();
  if (cleaned.startsWith(headBare)) {
    const rest = cleaned.slice(headBare.length).replace(/^[.!?\s]+/, "").trim();
    return rest.length > 25 ? rest : "";
  }
  // Headline didn't come from a literal prefix — return rest after the
  // first sentence boundary instead.
  const idx = cleaned.search(/[.!?]\s/);
  if (idx > 0) return cleaned.slice(idx + 1).trim();
  return "";
}

function buildDigestMd(
  lang: Lang,
  posts: PostRow[],
  stories: Story[],
  quoteOfDay: string,
  totalCandidates: number,
  totalSources: number,
): string {
  const lines: string[] = [];
  const date = todayDateRu();
  const c = COPY[lang];
  lines.push(`${c.header} · ${date}`);
  lines.push("");
  if (quoteOfDay) {
    lines.push(`_${quoteOfDay}_`);
    lines.push("");
  }

  type Bucket = { post: PostRow; story: Story };
  const buckets = new Map<string, Bucket[]>();
  for (let i = 0; i < posts.length; i++) {
    let rubric = stories[i].rubric;
    if (!rubric || !RUBRICS.some((r) => r.slug === rubric)) rubric = "events";
    if (!buckets.has(rubric)) buckets.set(rubric, []);
    buckets.get(rubric)!.push({ post: posts[i], story: stories[i] });
  }

  for (const r of RUBRICS) {
    const items = buckets.get(r.slug);
    if (!items || items.length === 0) continue;
    lines.push(`${r.emoji} **${r.label[lang]}**`);
    lines.push("");
    for (const { post, story } of items) {
      const district = post.district ? ` · ${post.district}` : "";
      const local = story[lang] ?? { headline: story.headline, body: story.body };
      lines.push(`**${local.headline}**`);
      if (local.body) {
        lines.push("");
        lines.push(local.body);
      }
      lines.push("");
      if (post.url) {
        lines.push(`[${c.source}](${post.url}) · _${post.source_name}_${district}`);
      } else {
        lines.push(`_${post.source_name}_${district}`);
      }
      lines.push("");
    }
  }

  lines.push(c.stats(totalCandidates, totalSources));
  lines.push("");
  lines.push(c.prepared);
  lines.push("");
  lines.push(c.subscribe);
  return lines.join("\n");
}

// ─── Main ──────────────────────────────────────────────────────────────────

async function main() {
  const startedAt = new Date().toISOString();
  console.log(`[${startedAt}] Tashkent digest starting`);

  // Idempotency — don't double-publish if cron fires twice the same day.
  const state = loadDailyState(STATE_FILE);
  if (alreadyPublishedToday(state)) {
    console.log(`Digest already published today (${state.last_published[tashkentIso()]}). FORCE=1 to re-publish.`);
    return;
  }

  const posts = readPosts();
  const totalSources = new Set(posts.map((p) => p.source_name)).size;
  console.log(
    `Found ${posts.length} candidate posts (last 24h, tashkent, summary set), ${totalSources} sources`,
  );
  if (posts.length < MIN_POSTS_FOR_DIGEST) {
    const msg = `ℹ️ tashkent-digest: only ${posts.length} candidate posts (need ${MIN_POSTS_FOR_DIGEST}) — skipping today`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }

  const picked = curate(posts);
  console.log(`Curated ${picked.length} stories:`);
  for (const p of picked) {
    console.log(
      `  - id=${p.id} tier=${classifySource(p.source_name)} sentiment=${p.sentiment_label} src=${p.source_name}`,
    );
  }

  const rawStories: Story[] = picked.map((p) => {
    const summary = (p.summary ?? "").trim().replace(/\s+/g, " ");
    const headline = headlineFromSummary(summary);
    return { headline, body: bodyFromSummary(summary, headline) };
  });

  const orKey = readOpenRouterKey();
  let humanized: HumanizerOutput = { stories: rawStories, quote_of_day: "", image_theme: "" };
  if (orKey && process.env.SKIP_HUMANIZER !== "1") {
    console.log(`Humanizing ${rawStories.length} stories via ${HUMANIZER_MODEL}...`);
    humanized = await humanize(rawStories, orKey);
    console.log(`  quote ru: ${humanized.quote_of_day.ru}`);
    console.log(`  image_theme: ${humanized.image_theme}`);
    await fixUzCyrillicLeaks(humanized, orKey);
  } else if (!orKey) {
    console.log("No OpenRouter key — skipping humanizer pass, shipping raw");
  }

  // Daily image — runs in parallel with the rest of the prep.
  let imagePromise: Promise<Buffer | null> = Promise.resolve(null);
  if (orKey && process.env.SKIP_IMAGE !== "1") {
    console.log("Generating daily image...");
    imagePromise = generateDailyImage(humanized.image_theme, orKey);
  }

  // Build source markdown per channel (publishAll will MV2-convert).
  const md: Record<LibLang, string> = {
    ru: buildDigestMd("ru", picked, humanized.stories, humanized.quote_of_day.ru, posts.length, totalSources),
    uz: buildDigestMd("uz", picked, humanized.stories, humanized.quote_of_day.uz, posts.length, totalSources),
    en: buildDigestMd("en", picked, humanized.stories, humanized.quote_of_day.en, posts.length, totalSources),
  };

  const imageBytes = await imagePromise;
  console.log(`Image: ${imageBytes ? imageBytes.length + " bytes" : "skipped/failed"}`);

  // QC pre-flight — too-short body = the curate stage failed silently.
  const qc = qcCheck({
    ru: { body: md.ru }, uz: { body: md.uz }, en: { body: md.en },
  }, { minBody: 200, maxBody: 12000 });
  if (!qc.ok) {
    const msg = `❌ tashkent-digest QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  if (process.env.DRY_RUN === "1") {
    const { markdownToMv2 } = await import("./lib/publish.ts");
    for (const lang of ["ru", "uz", "en"] as LibLang[]) {
      console.log(`\n--- DIGEST (${lang} dry run) ---`);
      console.log(await markdownToMv2(md[lang]));
      console.log("--- end ---");
    }
    if (imageBytes) {
      const path = `/tmp/tashkent-digest-image-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, imageBytes);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image: imageBytes });

  // Idempotency: mark today as published.
  markPublishedToday(state);
  saveDailyState(STATE_FILE, state);

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-digest partial failure ${tashkentIso()}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] Tashkent digest done`);
}

main().catch(async (err) => {
  console.error("Digest run failed:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-digest fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
