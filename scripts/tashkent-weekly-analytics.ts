/**
 * Sunday weekly analytics post — aggregate stats from cpr_analytics.db for the
 * past 7 days (active districts, top topics, sentiment ratio, sources) wrapped
 * in a digestible summary with a chart-style illustration.
 *
 * Schedule: Sunday 19:00 Tashkent. Cost: ~$0.04.
 */

import { Database } from "bun:sqlite";
import { CHANNELS, type Lang } from "./lib/channels.ts";
import { ANALYTICS_DB, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { tashkentIso } from "./lib/idempotency.ts";

const RUBRIC = "analytics";

interface Stats {
  totalPosts: number; totalSources: number;
  positive: number; negative: number; neutral: number;
  topDistricts: { name: string; count: number }[];
  topTopics: { tag: string; count: number }[];
  topSources: { name: string; count: number }[];
  hokimiyatPosts: number;
}

function collectStats(): Stats {
  const db = new Database(ANALYTICS_DB, { readonly: true });
  const q = (sql: string) => db.query<{ n: number }, []>(sql).get()!.n;
  const totalPosts    = q(`SELECT count(*) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day')`);
  const totalSources  = q(`SELECT count(DISTINCT source_name) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day')`);
  const positive      = q(`SELECT count(*) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND sentiment_label = 'positive'`);
  const negative      = q(`SELECT count(*) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND sentiment_label = 'negative'`);
  const neutral       = q(`SELECT count(*) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND sentiment_label = 'neutral'`);
  const hokimiyatPosts= q(`SELECT count(*) as n FROM posts WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND hokimiyat_related = 1`);
  const topDistricts = db.query<{ name: string; count: number }, []>(`
    SELECT district as name, count(*) as count FROM posts
    WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND district IS NOT NULL AND district != ''
    GROUP BY district ORDER BY count DESC LIMIT 5
  `).all();
  const topSources = db.query<{ name: string; count: number }, []>(`
    SELECT source_name as name, count(*) as count FROM posts
    WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day')
    GROUP BY source_name ORDER BY count DESC LIMIT 5
  `).all();
  const tagged = db.query<{ tags: string }, []>(`
    SELECT topic_tags as tags FROM posts
    WHERE is_tashkent_city = 1 AND published_at >= datetime('now', '-7 day') AND topic_tags IS NOT NULL
  `).all();
  const topicMap = new Map<string, number>();
  for (const row of tagged) {
    try {
      const arr = JSON.parse(row.tags) as string[];
      for (const t of arr) {
        const key = t.toLowerCase().trim();
        if (key.length > 2) topicMap.set(key, (topicMap.get(key) ?? 0) + 1);
      }
    } catch { /* skip */ }
  }
  const topTopics = Array.from(topicMap.entries())
    .map(([tag, count]) => ({ tag, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 7);

  db.close();
  return { totalPosts, totalSources, positive, negative, neutral, topDistricts, topTopics, topSources, hokimiyatPosts };
}

interface AnalyticsContent {
  ru: { intro: string; takeaway: string };
  uz: { intro: string; takeaway: string };
  en: { intro: string; takeaway: string };
  topics_uz: string[];
  topics_en: string[];
  image_brief: string;
}

const DISTRICT_NAMES: Record<string, { uz: string; en: string }> = {
  "Чиланзарский":      { uz: "Chilonzor",       en: "Chilanzar" },
  "Бектемирский":      { uz: "Bektemir",        en: "Bektemir" },
  "Яшнабадский":       { uz: "Yashnobod",       en: "Yashnabad" },
  "Яккасарайский":     { uz: "Yakkasaroy",      en: "Yakkasaray" },
  "Мирзо-Улугбекский": { uz: "Mirzo Ulug'bek",  en: "Mirzo-Ulugbek" },
  "Юнусабадский":      { uz: "Yunusobod",       en: "Yunusabad" },
  "Шайхантахурский":   { uz: "Shayxontohur",    en: "Shaykhantakhur" },
  "Сергелийский":      { uz: "Sergeli",         en: "Sergeli" },
  "Мирабадский":       { uz: "Mirobod",         en: "Mirabad" },
  "Алмазарский":       { uz: "Olmazor",         en: "Almazar" },
  "Учтепинский":       { uz: "Uchtepa",         en: "Uchtepa" },
};
function localizeDistrict(name: string, lang: Lang): string {
  if (lang === "ru") return name;
  return DISTRICT_NAMES[name]?.[lang] ?? name;
}

async function generate(stats: Stats, key: string): Promise<AnalyticsContent | null> {
  const summaryForLLM = `
Total posts about Tashkent city this past week: ${stats.totalPosts}
Sources active: ${stats.totalSources}
Sentiment split — positive ${stats.positive}, neutral ${stats.neutral}, negative ${stats.negative}
Hokimiyat-related posts: ${stats.hokimiyatPosts}

Top districts by activity:
${stats.topDistricts.map((d) => `  ${d.name}: ${d.count}`).join("\n")}

Top topics:
${stats.topTopics.map((t) => `  ${t.tag}: ${t.count}`).join("\n")}

Top sources by post count:
${stats.topSources.map((s) => `  ${s.name}: ${s.count}`).join("\n")}
`.trim();

  const topicList = stats.topTopics.slice(0, 6).map((t) => t.tag);
  const prompt = `Write a Sunday weekly analytics summary for three sibling Tashkent channels.

Stats you have:
${summaryForLLM}

For EACH language (ru, uz, en) produce:
- intro: 1-2 sentences, max 240 chars — frame the week. What stood out? Mention positivity ratio if interesting. Warm-curious tone, not statistical.
- takeaway: 1-2 sentences, max 240 chars — softer "what does this tell us about the city" interpretation. Optimistic where honest.

Russian: natural, journalistic-warm.
Uzbek (Latin): standard literary, NO Cyrillic, no Russianisms.
English: friendly editor's voice.

ALSO produce:
- topics_uz: array of exactly ${topicList.length} short Uzbek-Latin translations of these Russian topic words IN THE SAME ORDER: [${topicList.map((t) => JSON.stringify(t)).join(", ")}]. One word each. NO Cyrillic.
- topics_en: array of exactly ${topicList.length} short English translations of those same words IN THE SAME ORDER.
- image_brief: 4-7 Russian words for a chart/dashboard-style illustration.

Return JSON only:
{
  "ru": {"intro": "...", "takeaway": "..."},
  "uz": {"intro": "...", "takeaway": "..."},
  "en": {"intro": "...", "takeaway": "..."},
  "topics_uz": ["...", "..."],
  "topics_en": ["...", "..."],
  "image_brief": "..."
}`;

  return await callHaikuJson<AnalyticsContent>(
    prompt, key,
    (p): p is AnalyticsContent => {
      if (!p || typeof p !== "object") return false;
      const c = p as AnalyticsContent;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        if (typeof c[lang]?.intro !== "string" || typeof c[lang]?.takeaway !== "string") return false;
      }
      return Array.isArray(c.topics_uz) && Array.isArray(c.topics_en) && typeof c.image_brief === "string";
    },
    { maxTokens: 1200 },
  );
}

const HEADER_BY_LANG: Record<Lang, string> = {
  ru: "📊 **Ташкент: неделя в цифрах**",
  uz: "📊 **Toshkent: hafta raqamlarda**",
  en: "📊 **Tashkent: a week in numbers**",
};
const STATS_LABEL: Record<Lang, { posts: string; sources: string; positive: string; districts: string; topics: string }> = {
  ru: { posts: "постов о Ташкенте", sources: "источников", positive: "позитивных", districts: "Активные районы", topics: "Главные темы" },
  uz: { posts: "Toshkent haqidagi postlar", sources: "manbalar", positive: "ijobiy", districts: "Faol tumanlar", topics: "Asosiy mavzular" },
  en: { posts: "Tashkent posts", sources: "sources", positive: "positive", districts: "Active districts", topics: "Top topics" },
};
const SUBSCRIBE_BY_LANG: Record<Lang, string> = {
  ru: "👉 Подпишись: [@TashkentSegodnia](https://t.me/TashkentSegodnia) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews)",
  uz: "👉 Obuna bo'ling: [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  en: "👉 Subscribe: [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
};
const PREPARED: Record<Lang, string> = {
  ru: "_Подготовлено Amir AI · CPR Media Lab_",
  uz: "_Amir AI tomonidan tayyorlandi · CPR Media Lab_",
  en: "_Curated by Amir AI · CPR Media Lab_",
};

function todayLocalized(lang: Lang): string {
  const locale = lang === "ru" ? "ru-RU" : "en-GB";
  const d = new Intl.DateTimeFormat(locale, { day: "2-digit", month: "long", year: "numeric", timeZone: "Asia/Tashkent" }).format(new Date());
  if (lang === "uz") {
    const UZ_MONTHS: Record<string, string> = {
      "January": "yanvar", "February": "fevral", "March": "mart", "April": "aprel",
      "May": "may", "June": "iyun", "July": "iyul", "August": "avgust",
      "September": "sentabr", "October": "oktabr", "November": "noyabr", "December": "dekabr",
    };
    let out = d;
    for (const [en, uz] of Object.entries(UZ_MONTHS)) out = out.replace(en, uz);
    return out;
  }
  return d;
}

function buildPostMd(lang: Lang, stats: Stats, content: AnalyticsContent): string {
  const labels = STATS_LABEL[lang];
  const lines: string[] = [];
  lines.push(`${HEADER_BY_LANG[lang]} · ${todayLocalized(lang)}`);
  lines.push("");
  lines.push(`_${content[lang].intro}_`);
  lines.push("");
  const positivePct = stats.totalPosts > 0 ? Math.round((stats.positive / stats.totalPosts) * 100) : 0;
  lines.push(`📈 **${stats.totalPosts}** ${labels.posts} · **${stats.totalSources}** ${labels.sources} · **${positivePct}%** ${labels.positive}`);
  lines.push("");
  if (stats.topDistricts.length > 0) {
    lines.push(`🗺 **${labels.districts}**`);
    for (const d of stats.topDistricts.slice(0, 5)) lines.push(`• ${localizeDistrict(d.name, lang)} — ${d.count}`);
    lines.push("");
  }
  const topicWords = lang === "ru"
    ? stats.topTopics.slice(0, 6).map((t) => t.tag)
    : (lang === "uz" ? content.topics_uz : content.topics_en);
  if (stats.topTopics.length > 0 && topicWords.length > 0) {
    lines.push(`🔖 **${labels.topics}**`);
    const top = stats.topTopics.slice(0, 6).map((t, i) => `${topicWords[i] ?? t.tag} (${t.count})`).join(" · ");
    lines.push(top);
    lines.push("");
  }
  lines.push(content[lang].takeaway);
  lines.push("");
  lines.push(PREPARED[lang]);
  lines.push("");
  lines.push(SUBSCRIBE_BY_LANG[lang]);
  return lines.join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-analytics starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const stats = collectStats();
  console.log(`Stats: ${stats.totalPosts} posts, ${stats.totalSources} sources, ${stats.positive}+ / ${stats.negative}- / ${stats.neutral}~`);
  if (stats.totalPosts < 20) {
    const msg = `ℹ️ tashkent-analytics: not enough data (${stats.totalPosts} posts) — skipping`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }

  const content = await generate(stats, orKey);
  if (!content) {
    const msg = `❌ tashkent-analytics: generation failed`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log(`Image brief: ${content.image_brief}`);

  const qc = qcCheck({
    ru: { body: content.ru.intro + " " + content.ru.takeaway },
    uz: { body: content.uz.intro + " " + content.uz.takeaway },
    en: { body: content.en.intro + " " + content.en.takeaway },
  }, { minBody: 80, maxBody: 1200 });
  if (!qc.ok) {
    const msg = `❌ tashkent-analytics QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({
    theme: content.image_brief,
    mood: "neutral",
    extra: "Compose: stylized abstract bar chart or pie chart integrated as a city silhouette element — Tashkent City towers with subtle chart-shape hints, sunburst rays, Charvak mountains silhouette in distance. No actual numbers/text in the image.",
    key: orKey,
  });
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", stats, content),
    uz: buildPostMd("uz", stats, content),
    en: buildPostMd("en", stats, content),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/analytics-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-analytics partial failure ${tashkentIso()}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-analytics done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-analytics fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
