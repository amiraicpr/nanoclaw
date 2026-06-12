/**
 * Weekly «🌟 Герой недели» rubric — Haiku picks one inspiring named individual
 * from cpr_analytics.db positive posts of the last 7 days, writes a tribute
 * in three languages. Image is a stylized SCENE (not a portrait — we don't
 * want hallucinated faces).
 *
 * Schedule: Friday 19:00 Tashkent. Cost: ~$0.05.
 */

import { Database } from "bun:sqlite";
import { CHANNELS, type Lang } from "./lib/channels.ts";
import { ANALYTICS_DB, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { tashkentIso } from "./lib/idempotency.ts";

const RUBRIC = "hero";
const POOL_SIZE = 40;

interface PoolEntry {
  id: number; source_name: string; summary: string;
  url: string | null; district: string | null; officials: string | null;
}

function readPool(): PoolEntry[] {
  const db = new Database(ANALYTICS_DB, { readonly: true });
  const rows = db.query<PoolEntry, []>(`
    SELECT id, source_name, summary, url, district, officials
    FROM posts
    WHERE is_tashkent_city = 1
      AND published_at >= datetime('now', '-7 day')
      AND sentiment_label = 'positive'
      AND summary IS NOT NULL
      AND length(summary) >= 80
    ORDER BY id DESC
    LIMIT ${POOL_SIZE * 2}
  `).all();
  db.close();
  return rows.slice(0, POOL_SIZE);
}

interface SelectorOutput {
  source_post_id: number | null;
  hero_name: string;
  hero_role: string;
  ru: { headline: string; body: string };
  uz: { headline: string; body: string };
  en: { headline: string; body: string };
  image_brief: string;
}

async function selectHero(pool: PoolEntry[], key: string): Promise<SelectorOutput | null> {
  const numbered = pool.map((p) => `### Post ${p.id}\n${p.summary.slice(0, 400)}`).join("\n\n");
  const prompt = `From the candidate posts below, pick the ONE most inspiring real named individual who made Tashkent better this past week. They must be:
- A named real person (citizen, teacher, official, volunteer, doctor, artist, athlete, child) — NOT an institution, company, or anonymous group
- Their action must be net-positive and concrete
- The story should genuinely move people

If no single named individual stands out, return source_post_id: null and empty hero_name.

When you pick someone, write a tribute post for them in three languages. Tone: warm, human, specific. Honor what they did. Don't make up facts not in the post.

Structure each language version:
- headline: 60-110 chars, includes the person's name + what makes them remarkable
- body: 3-5 short sentences, max 600 chars — what they did, why it matters

Also provide:
- hero_name: their name as it appears in the post
- hero_role: 2-5 words ("учитель школы №25", "доктор-хирург", "волонтёр")
- image_brief: 6-10 Russian words describing a stylized SCENE that evokes their work (NOT a portrait of their face)

Return JSON only:
{
  "source_post_id": <number or null>,
  "hero_name": "...",
  "hero_role": "...",
  "ru": { "headline": "...", "body": "..." },
  "uz": { "headline": "...", "body": "..." },
  "en": { "headline": "...", "body": "..." },
  "image_brief": "..."
}

Candidates:

${numbered}`;

  return await callHaikuJson<SelectorOutput>(
    prompt, key,
    (p): p is SelectorOutput => {
      if (!p || typeof p !== "object") return false;
      const s = p as SelectorOutput;
      return typeof s.hero_name === "string" && !!s.ru?.headline && !!s.uz?.headline && !!s.en?.headline
        && typeof s.image_brief === "string";
    },
    { maxTokens: 5000 },
  );
}

function todayRu(): string {
  return new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "long", year: "numeric", timeZone: "Asia/Tashkent" }).format(new Date());
}

const HEADER_BY_LANG: Record<Lang, string> = {
  ru: "🌟 **Герой недели**",
  uz: "🌟 **Hafta qahramoni**",
  en: "🌟 **Hero of the week**",
};
const SOURCE_BY_LANG: Record<Lang, string> = {
  ru: "→ исходная история", uz: "→ asl voqea", en: "→ original story",
};
const SUBSCRIBE_BY_LANG: Record<Lang, string> = {
  ru: "👉 Подпишись: [@TashkentSegodnia](https://t.me/TashkentSegodnia) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews)",
  uz: "👉 Obuna bo'ling: [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
  en: "👉 Subscribe: [@TashkentTodayNews](https://t.me/TashkentTodayNews) · [@ToshkentBugunNews](https://t.me/ToshkentBugunNews) · [@TashkentSegodnia](https://t.me/TashkentSegodnia)",
};
const PREPARED_BY_LANG: Record<Lang, string> = {
  ru: "_Подготовлено Amir AI · CPR Media Lab_",
  uz: "_Amir AI tomonidan tayyorlandi · CPR Media Lab_",
  en: "_Curated by Amir AI · CPR Media Lab_",
};

function buildPostMd(lang: Lang, hero: SelectorOutput, sourcePost: PoolEntry | null): string {
  const local = hero[lang];
  const lines: string[] = [];
  lines.push(`${HEADER_BY_LANG[lang]} · ${todayRu()}`);
  lines.push("");
  lines.push(`**${local.headline}**`);
  lines.push("");
  lines.push(local.body);
  lines.push("");
  if (sourcePost?.url) {
    lines.push(`[${SOURCE_BY_LANG[lang]}](${sourcePost.url}) · _${sourcePost.source_name}_`);
    lines.push("");
  }
  lines.push(PREPARED_BY_LANG[lang]);
  lines.push("");
  lines.push(SUBSCRIBE_BY_LANG[lang]);
  return lines.join("\n");
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-hero starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const pool = readPool();
  console.log(`Pool: ${pool.length} positive stories from last 7 days`);
  if (pool.length < 5) {
    const msg = `ℹ️ tashkent-hero: pool too small (${pool.length}) — skipping this week`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }

  const hero = await selectHero(pool, orKey);
  if (!hero) {
    const msg = `❌ tashkent-hero: selector failed`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  if (!hero.hero_name || hero.source_post_id == null) {
    const msg = `ℹ️ tashkent-hero: no suitable hero this week — skipping (selector returned null)`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    return;
  }
  console.log(`Hero: ${hero.hero_name} (${hero.hero_role}) — source post ${hero.source_post_id}`);

  const sourcePost = pool.find((p) => p.id === hero.source_post_id) ?? null;

  // Hero often references a Russian-named person; allow 10% Cyrillic in UZ
  // (covers full proper-name spelling).
  const qc = qcCheck({
    ru: { title: hero.ru.headline, body: hero.ru.body },
    uz: { title: hero.uz.headline, body: hero.uz.body },
    en: { title: hero.en.headline, body: hero.en.body },
  }, { minBody: 100, maxBody: 2000, uzCyrillicTolerance: 0.10 });
  if (!qc.ok) {
    const msg = `❌ tashkent-hero QC failed:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }

  const imagePromise = generateImage({
    theme: hero.image_brief,
    mood: "celebratory",
    extra: "CRITICAL: Don't draw a face / portrait of any specific person. Show the scene of their work — stylized figures from behind, in silhouette, or peripheral.",
    key: orKey,
  });

  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", hero, sourcePost),
    uz: buildPostMd("uz", hero, sourcePost),
    en: buildPostMd("en", hero, sourcePost),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/hero-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });

  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-hero partial failure ${tashkentIso()} (${hero.hero_name}):\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-hero done`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-hero fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
