/**
 * Daily morning post «Доброе утро, Ташкент» for the channel family.
 *
 * Fires 08:00 Tashkent every day. Warm greeting + weather + moon + traffic.
 * The historical/holiday «📅 Сегодня в Ташкенте» card is published separately
 * at 09:00 by `tashkent-today.ts` — this script is purely the morning anchor.
 *
 * Reliability is delegated to `scripts/lib/*`:
 *   idempotency · late-detection · QC · retry · alerts to SMM group.
 *
 * Cost per run: ~$0.04.
 */

import { readFileSync } from "node:fs";
import { CHANNELS, SUBSCRIBE, type Lang } from "./lib/channels.ts";
import { SCRIPTS_DATA, readBotToken, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson, polishUzbek } from "./lib/llm.ts";
import { generateImage } from "./lib/image.ts";
import { publishAll, notifyAlerts } from "./lib/publish.ts";
import { qcCheck } from "./lib/qc.ts";
import { loadDailyState, saveDailyState, alreadyPublishedToday, markPublishedToday, tashkentIso } from "./lib/idempotency.ts";
import { lateStatus, tashkentHour } from "./lib/cron-stale.ts";

const RUBRIC = "morning";
const SCHEDULED_HOUR = 8;
const STATE_FILE = "tashkent-morning-state.json";

// ─── Weather ──────────────────────────────────────────────────────────────

async function fetchWeather(): Promise<string> {
  try {
    const url = "https://api.open-meteo.com/v1/forecast?latitude=41.3111&longitude=69.2797&hourly=temperature_2m,weather_code&timezone=Asia%2FTashkent&forecast_days=1";
    const res = await fetch(url);
    if (!res.ok) return "";
    const data = await res.json();
    const temps: number[] = data.hourly?.temperature_2m ?? [];
    const codes: number[] = data.hourly?.weather_code ?? [];
    if (temps.length === 0) return "";
    const morning = temps[8] ?? temps[0];
    const noon = temps[14] ?? temps[Math.floor(temps.length / 2)];
    const evening = temps[20] ?? temps[temps.length - 1];
    const code = codes[Math.floor(codes.length / 2)] ?? 0;
    const conditionByCode: Record<number, string> = {
      0: "ясно", 1: "почти ясно", 2: "переменная облачность", 3: "пасмурно",
      45: "туман", 48: "туман", 51: "морось", 53: "морось", 55: "морось",
      61: "дождь", 63: "дождь", 65: "сильный дождь", 71: "снег", 73: "снег",
      75: "снег", 80: "ливень", 81: "ливень", 82: "сильный ливень",
      95: "гроза", 96: "гроза с градом", 99: "гроза",
    };
    const condition = conditionByCode[code] ?? "переменчиво";
    return `утром ${Math.round(morning)}°, днём ${Math.round(noon)}°, вечером ${Math.round(evening)}°, ${condition}`;
  } catch { return ""; }
}

// ─── Astronomical moon phase ───────────────────────────────────────────────

function moonPhase(date: Date = new Date()): { phase: number; name_ru: string; illum: number } {
  const synodic = 29.530588853;
  const refNew = Date.UTC(2000, 0, 6, 18, 14, 0);
  const days = (date.getTime() - refNew) / 86400000;
  const phase = ((days % synodic) + synodic) % synodic / synodic;
  const illum = Math.round((1 - Math.cos(phase * 2 * Math.PI)) / 2 * 100);
  let name_ru: string;
  if (phase < 0.03 || phase > 0.97) name_ru = "новолуние";
  else if (phase < 0.22) name_ru = "молодая луна";
  else if (phase < 0.28) name_ru = "первая четверть";
  else if (phase < 0.47) name_ru = "растущая луна";
  else if (phase < 0.53) name_ru = "полнолуние";
  else if (phase < 0.72) name_ru = "убывающая луна";
  else if (phase < 0.78) name_ru = "последняя четверть";
  else name_ru = "старая луна";
  return { phase, name_ru, illum };
}

// ─── Traffic note (day-of-week based) ─────────────────────────────────────

function trafficNote(date: Date = new Date()): string {
  const wd = new Intl.DateTimeFormat("en-US", { weekday: "long", timeZone: "Asia/Tashkent" }).format(date).toLowerCase();
  if (wd === "saturday") return "На выходных в центре спокойнее, но к рынкам Чорсу и Мирабад к полудню пробки.";
  if (wd === "sunday")   return "Воскресенье — самый тихий день для дорог в центре. Удобно перемещаться по городу.";
  if (wd === "monday")   return "Начало недели — пробки в центре с 8 до 10, на Ракатбоши и Бунёдкоре особенно. Закладывайте +20 мин.";
  if (wd === "friday")   return "Пятница: к вечеру традиционно загруженно на выездах из центра. После 17:00 пробки до часа.";
  return "Будни — стандартный график: пробки 08-10 и 17-20, активные направления Амира Темура, Шота Руставели, Малой кольцевой.";
}

// ─── Non-working day context ───────────────────────────────────────────────

interface NonWorkingYear { rest_days?: string[]; work_days?: string[]; religious_holidays?: Record<string, string> }
interface NonWorkingContext {
  is_off_today: boolean;
  consecutive_off_today: number;
  days_off_starting_tomorrow: number;
  upcoming_long_break: { starts_in_days: number; total_days: number } | null;
}

function loadNonWorkingYears(): Record<string, NonWorkingYear> {
  try { return JSON.parse(readFileSync(`${SCRIPTS_DATA}/tashkent-non-working-days.json`, "utf8")); }
  catch { return {}; }
}
function isoTash(date: Date): string {
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Tashkent" }).format(date);
}
function isNonWorkingDay(date: Date, years: Record<string, NonWorkingYear>): boolean {
  const iso = isoTash(date);
  const year = iso.slice(0, 4);
  const wd = new Intl.DateTimeFormat("en-US", { weekday: "long", timeZone: "Asia/Tashkent" }).format(date).toLowerCase();
  const isWeekend = wd === "saturday" || wd === "sunday";
  const cfg = years[year];
  if (!cfg) return isWeekend;
  if (cfg.rest_days?.includes(iso)) return true;
  if (cfg.work_days?.includes(iso)) return false;
  if (cfg.religious_holidays && Object.values(cfg.religious_holidays).includes(iso)) return true;
  return isWeekend;
}
function nonWorkingContext(now: Date = new Date()): NonWorkingContext {
  const years = loadNonWorkingYears();
  const today = new Date(now);
  const is_off_today = isNonWorkingDay(today, years);
  function countConsecutiveOff(startOffsetDays: number): number {
    let count = 0;
    for (let i = 0; i < 14; i++) {
      const d = new Date(today);
      d.setUTCDate(d.getUTCDate() + startOffsetDays + i);
      if (isNonWorkingDay(d, years)) count++;
      else break;
    }
    return count;
  }
  const consecutive_off_today = is_off_today ? countConsecutiveOff(0) : 0;
  const days_off_starting_tomorrow = countConsecutiveOff(1);
  let upcoming_long_break: NonWorkingContext["upcoming_long_break"] = null;
  for (let i = 1; i <= 7; i++) {
    const d = new Date(today);
    d.setUTCDate(d.getUTCDate() + i);
    if (isNonWorkingDay(d, years)) {
      let len = 0;
      for (let j = 0; j < 14; j++) {
        const c = new Date(d);
        c.setUTCDate(c.getUTCDate() + j);
        if (isNonWorkingDay(c, years)) len++;
        else break;
      }
      if (len >= 3) upcoming_long_break = { starts_in_days: i, total_days: len };
      break;
    }
  }
  return { is_off_today, consecutive_off_today, days_off_starting_tomorrow, upcoming_long_break };
}

// ─── Content generation ────────────────────────────────────────────────────

interface MorningContent {
  ru: { greeting: string; line: string; moon: string; traffic: string };
  uz: { greeting: string; line: string; moon: string; traffic: string };
  en: { greeting: string; line: string; moon: string; traffic: string };
  image_brief: string;
}

async function generate(
  weather: string,
  moon: { name_ru: string; illum: number },
  traffic_ru: string,
  nonWorking: NonWorkingContext,
  key: string,
): Promise<MorningContent | null> {
  const today = new Date();
  const tashkentDay = new Intl.DateTimeFormat("ru-RU", { weekday: "long", timeZone: "Asia/Tashkent" }).format(today);
  const monthDay = new Intl.DateTimeFormat("ru-RU", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(today);
  const monthDayEn = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "long", timeZone: "Asia/Tashkent" }).format(today);

  let weekendNote = "";
  if (nonWorking.is_off_today && nonWorking.consecutive_off_today >= 3) {
    weekendNote = `\n- ВАЖНО для тона: сегодня выходной, и впереди ещё ${nonWorking.consecutive_off_today - 1} нерабочих дня (всего длинные выходные ${nonWorking.consecutive_off_today} дней подряд). Упомяни это в \`line\` тепло — «у нас длинные выходные», «время для семьи / прогулок / отдыха».`;
  } else if (nonWorking.is_off_today) {
    weekendNote = `\n- ВАЖНО для тона: сегодня нерабочий день. Упомяни это в \`line\` коротко — «у вас сегодня выходной», «можно никуда не спешить».`;
  } else if (nonWorking.upcoming_long_break) {
    const { starts_in_days, total_days } = nonWorking.upcoming_long_break;
    const whenWord = starts_in_days === 1 ? "завтра" : `через ${starts_in_days} ${starts_in_days < 5 ? "дня" : "дней"}`;
    weekendNote = `\n- ВАЖНО для тона: ${whenWord} начинаются длинные выходные на ${total_days} дня. Упомяни это в \`line\` тепло — «впереди длинные выходные», «можно планировать поездку», «отдых не за горами».`;
  } else if (nonWorking.days_off_starting_tomorrow >= 1) {
    weekendNote = `\n- ВАЖНО для тона: завтра выходной (${nonWorking.days_off_starting_tomorrow} нерабочих дня подряд начиная с завтра). Упомяни в \`line\` короткое — «завтра выходной» — если уместно по тону дня.`;
  }

  const prompt = `Compose a warm morning post for three sibling Telegram channels about Tashkent — Russian, Uzbek (Latin), English.

Context: today is ${tashkentDay}, ${monthDay} (English: ${monthDayEn}). Weather (Russian): ${weather || "не доступен"}.

Precomputed facts to incorporate:
- Moon phase right now: «${moon.name_ru}», освещённость ~${moon.illum}%.
- Traffic note (RU base): «${traffic_ru}»${weekendNote}

For EACH language (ru / uz / en) produce:
- greeting: 1 line, max 80 chars — warm "good morning" tied to weather/day-of-week.
- line: 1-2 sentences, max 220 chars — soft mood / encouragement / weather hook. NOT news.
- moon: 1 short sentence, max 160 chars — наблюдение о фазе луны и её настроении. Без эзотерики.
- traffic: 1-2 sentences, max 200 chars — natural rewrite of the RU base.

Tone rules:
- Russian = natural, warm, нейтрально-современная подача.
- Uzbek (Latin) = standard literary, NO Cyrillic letters anywhere, no Russianisms.
- English = friendly, conversational.

ALSO produce:
- image_brief: 4-7 Russian words for the morning illustration — Tashkent dawn, mood, day vibe.

Return JSON only:
{
  "ru": {"greeting": "...", "line": "...", "moon": "...", "traffic": "..."},
  "uz": {"greeting": "...", "line": "...", "moon": "...", "traffic": "..."},
  "en": {"greeting": "...", "line": "...", "moon": "...", "traffic": "..."},
  "image_brief": "..."
}`;

  return await callHaikuJson<MorningContent>(
    prompt, key,
    (p): p is MorningContent => {
      if (!p || typeof p !== "object") return false;
      const c = p as MorningContent;
      for (const lang of ["ru", "uz", "en"] as Lang[]) {
        const v = c[lang];
        if (!v || typeof v.greeting !== "string" || typeof v.line !== "string" || typeof v.moon !== "string" || typeof v.traffic !== "string") return false;
      }
      return typeof c.image_brief === "string";
    },
    { maxTokens: 2400 },
  );
}

// ─── Rendering ────────────────────────────────────────────────────────────

const LABELS: Record<Lang, { weather: string; moon: string; traffic: string }> = {
  ru: { weather: "Погода", moon: "Луна сегодня", traffic: "Дороги" },
  uz: { weather: "Ob-havo", moon: "Bugun oy", traffic: "Yo'llar" },
  en: { weather: "Weather", moon: "Moon tonight", traffic: "Traffic" },
};
function buildPostMd(lang: Lang, c: MorningContent, weatherRu: string): string {
  const v = c[lang];
  const l = LABELS[lang];
  const lines: string[] = [];
  lines.push(`🌅 **${v.greeting}**`);
  lines.push("");
  lines.push(v.line);
  if (lang === "ru" && weatherRu) {
    lines.push("");
    lines.push(`🌡 _${l.weather}: ${weatherRu}._`);
  }
  lines.push("");
  lines.push(`🌙 **${l.moon}**`);
  lines.push(v.moon);
  lines.push("");
  lines.push(`🚗 **${l.traffic}**`);
  lines.push(v.traffic);
  lines.push("");
  lines.push(SUBSCRIBE[lang]);
  return lines.join("\n");
}

// ─── Main ─────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-morning starting`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const todayDate = tashkentIso();

  // 1. Idempotency
  const state = loadDailyState(STATE_FILE);
  if (alreadyPublishedToday(state)) {
    console.log(`Already published on ${todayDate} at ${state.last_published[todayDate]} — skipping. FORCE=1 to re-publish.`);
    return;
  }

  // 2. Late-publish cutoff — morning is time-sensitive, tighter cutoff than today.
  //   normal: 08-10, late: 11-12, skip: >=13 (don't say «доброе утро» after lunch)
  const late = lateStatus({ scheduledHour: SCHEDULED_HOUR, staleAfter: 11, skipAfter: 13 });
  if (late === "skip") {
    const msg = `⚠️ tashkent-morning: too late to say "good morning" (${tashkentHour()}:00 Tashkent). Skipping today.`;
    console.log(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    markPublishedToday(state, `skipped-late-${new Date().toISOString()}`);
    saveDailyState(STATE_FILE, state);
    return;
  }
  const isLate = late === "late";
  if (isLate) console.log(`⚠️ Running late: ${tashkentHour()}:00 Tashkent (scheduled ${SCHEDULED_HOUR}:00).`);

  // 3. Gather context
  const weather = await fetchWeather();
  console.log(`Weather: ${weather}`);
  const moon = moonPhase();
  console.log(`Moon: ${moon.name_ru} (~${moon.illum}%)`);
  const traffic_ru = trafficNote();
  console.log(`Traffic: ${traffic_ru}`);
  const nonWorking = nonWorkingContext();
  console.log(`Non-working: off_today=${nonWorking.is_off_today} consec=${nonWorking.consecutive_off_today} tomorrow=${nonWorking.days_off_starting_tomorrow} upcoming=${nonWorking.upcoming_long_break ? `${nonWorking.upcoming_long_break.total_days}d in ${nonWorking.upcoming_long_break.starts_in_days}d` : "none"}`);

  // 4. Generate
  let content = await generate(weather, moon, traffic_ru, nonWorking, orKey);
  if (!content) {
    const msg = `❌ tashkent-morning: generation failed for ${todayDate}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log(`Generated. Image brief: ${content.image_brief}`);

  // 5. UZ polish
  content.uz = await polishUzbek<"greeting" | "line" | "moon" | "traffic">(content.uz, content.ru, orKey);
  console.log("UZ polished");

  // 6. QC — bodies are short here so accept smaller minBody
  const qc = qcCheck({
    ru: { title: content.ru.greeting, body: content.ru.line + " " + content.ru.moon + " " + content.ru.traffic },
    uz: { title: content.uz.greeting, body: content.uz.line + " " + content.uz.moon + " " + content.uz.traffic },
    en: { title: content.en.greeting, body: content.en.line + " " + content.en.moon + " " + content.en.traffic },
  }, { minBody: 60, maxBody: 1800 });
  if (!qc.ok) {
    const msg = `❌ tashkent-morning QC failed for ${todayDate}:\n${qc.reasons.join("\n")}`;
    console.error(msg);
    if (process.env.DRY_RUN !== "1") await notifyAlerts(readBotToken(), msg);
    process.exit(1);
  }
  console.log("QC passed");

  // 7. Image
  const imagePromise = generateImage({ theme: content.image_brief, mood: "neutral", key: orKey });

  // 8. Render
  const md: Record<Lang, string> = {
    ru: buildPostMd("ru", content, weather),
    uz: buildPostMd("uz", content, weather),
    en: buildPostMd("en", content, weather),
  };
  const image = await imagePromise;
  console.log(`Image: ${image ? image.length + " bytes" : "skipped"}`);

  if (process.env.DRY_RUN === "1") {
    for (const ch of CHANNELS) console.log(`\n--- ${ch.lang} ---\n${md[ch.lang]}\n`);
    if (image) {
      const path = `/tmp/morning-${Date.now()}.png`;
      require("node:fs").writeFileSync(path, image);
      console.log(`Image saved to ${path}`);
    }
    return;
  }

  // 9. Publish
  const token = readBotToken();
  const result = await publishAll(token, { rubric: RUBRIC, md, image });

  // 10. Mark state
  markPublishedToday(state);
  saveDailyState(STATE_FILE, state);

  // 11. Alerts
  if (result.failed.length > 0) {
    await notifyAlerts(token, `⚠️ tashkent-morning partial failure ${todayDate}:\n${result.failed.map((f) => `${f.ch.lang}: ${f.reason}`).join("\n")}`);
  }
  if (isLate && result.failed.length === 0) {
    await notifyAlerts(token, `⏰ tashkent-morning published late on ${todayDate} at ${tashkentHour()}:00 Tashkent (scheduled ${SCHEDULED_HOUR}:00).`);
  }
  console.log(`[${new Date().toISOString()}] tashkent-morning done${isLate ? " (LATE)" : ""}`);
}

main().catch(async (err) => {
  console.error("fatal:", err);
  try {
    const token = readBotToken();
    await notifyAlerts(token, `❌ tashkent-morning fatal error ${tashkentIso()}: ${err instanceof Error ? err.message : err}`);
  } catch {}
  process.exit(1);
});
