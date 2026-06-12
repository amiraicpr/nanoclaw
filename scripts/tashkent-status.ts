/**
 * Status snapshot for the Tashkent channel rubrics — one command for the SMM
 * agent to answer «когда последний пост?», «какие рубрики ещё не вышли
 * сегодня?», «что в логах?».
 *
 * Reads:
 *   - tashkent-today-state.json          (today rubric idempotency)
 *   - published-posts.jsonl              (every channel-publish event)
 *   - logs/tashkent-*.{out,err}.log      (cron stdout/stderr — last 5 lines)
 *
 * Outputs a human-readable text block. No publish, no edits.
 */

import { readFileSync, existsSync } from "node:fs";

const SCRIPTS_DATA = process.env.SCRIPTS_DATA ?? "/Users/amirai/nanoclaw/scripts/data";
const LOGS_DIR     = process.env.LOGS_DIR     ?? "/Users/amirai/nanoclaw/logs";

interface PublishEntry {
  ts: string; rubric: string; lang: string; username: string; chat_id: string;
  photo_message_id?: number; text_message_id?: number; snippet?: string;
}

const SCHEDULE = [
  { rubric: "morning",   hour: 8,  weekday: null, label: "🌅 Доброе утро" },
  { rubric: "today",     hour: 9,  weekday: null, label: "📅 Сегодня в Ташкенте" },
  { rubric: "digest",    hour: 18, weekday: null, label: "📰 Дайджест" },
  { rubric: "lifehack",  hour: 16, weekday: 1,    label: "💡 Лайфхак" },
  { rubric: "old",       hour: 18, weekday: 2,    label: "🏛 Старый Ташкент" },
  { rubric: "citizens",  hour: 17, weekday: 3,    label: "🎤 Голос горожан" },
  { rubric: "weekend",   hour: 17, weekday: 4,    label: "🎪 Выходные" },
  { rubric: "hero",      hour: 19, weekday: 5,    label: "🌟 Герой недели" },
  { rubric: "city-guide",hour: 17, weekday: 6,    label: "🍽 Гид по городу" },
  { rubric: "analytics", hour: 19, weekday: 0,    label: "📊 Аналитика недели" },
];

function loadPublishLog(): PublishEntry[] {
  const p = `${SCRIPTS_DATA}/published-posts.jsonl`;
  if (!existsSync(p)) return [];
  return readFileSync(p, "utf8").split("\n").filter(Boolean)
    .map((l) => { try { return JSON.parse(l) as PublishEntry; } catch { return null; } })
    .filter((e): e is PublishEntry => e !== null);
}

function tashkentNow(): { iso: string; hour: number; weekday: number } {
  const now = new Date();
  const iso = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Tashkent" }).format(now);
  const hour = parseInt(new Intl.DateTimeFormat("en-US", { hour: "2-digit", hour12: false, timeZone: "Asia/Tashkent" }).format(now), 10);
  // 0 = Sunday, 6 = Saturday — matching launchd's Weekday convention
  const weekdayStr = new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: "Asia/Tashkent" }).format(now);
  const dayMap: Record<string, number> = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  return { iso, hour, weekday: dayMap[weekdayStr] };
}

function tashkentDateOfIso(iso: string): string {
  // Convert a UTC ISO timestamp to YYYY-MM-DD in Tashkent local TZ.
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Tashkent" }).format(new Date(iso));
}
function tashkentTimeOfIso(iso: string): string {
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Tashkent" }).format(new Date(iso));
}

function lastPublishByRubric(log: PublishEntry[]): Map<string, PublishEntry> {
  const last = new Map<string, PublishEntry>();
  // RU channel is canonical (always present)
  for (const e of log) {
    if (e.lang !== "ru") continue;
    const prev = last.get(e.rubric);
    if (!prev || new Date(e.ts).getTime() > new Date(prev.ts).getTime()) {
      last.set(e.rubric, e);
    }
  }
  return last;
}

function readLastLines(path: string, n: number): string[] {
  if (!existsSync(path)) return [];
  try {
    const lines = readFileSync(path, "utf8").split("\n");
    return lines.slice(-n - 1, -1); // skip trailing empty
  } catch { return []; }
}

function main(): void {
  const { iso, hour, weekday } = tashkentNow();
  const log = loadPublishLog();
  const last = lastPublishByRubric(log);

  console.log(`📊 Tashkent channels status — ${iso} ${String(hour).padStart(2, "0")}:xx Ташкент\n`);

  console.log("┌─ Last publish (RU channel) per rubric:");
  for (const s of SCHEDULE) {
    const e = last.get(s.rubric);
    if (e) {
      const dateLocal = tashkentDateOfIso(e.ts);
      const timeLocal = tashkentTimeOfIso(e.ts);
      const ago = Math.floor((Date.now() - new Date(e.ts).getTime()) / 3600_000);
      console.log(`│  ${s.label.padEnd(22)}  ${dateLocal} ${timeLocal}  (${ago}h ago)`);
    } else {
      console.log(`│  ${s.label.padEnd(22)}  — никогда —`);
    }
  }
  console.log("└─");

  console.log("\n┌─ Сегодня (Ташкент " + iso + "):");
  for (const s of SCHEDULE) {
    if (s.weekday !== null && s.weekday !== weekday) continue;  // not today
    const e = last.get(s.rubric);
    const publishedToday = e && tashkentDateOfIso(e.ts) === iso;
    const dueNow = hour >= s.hour;
    let status: string;
    if (publishedToday)    status = `✅ опубликовано ${tashkentTimeOfIso(e!.ts)}`;
    else if (dueNow)       status = `❌ должно было выйти в ${String(s.hour).padStart(2, "0")}:00 — НЕТ`;
    else                   status = `⏳ ожидается в ${String(s.hour).padStart(2, "0")}:00`;
    console.log(`│  ${s.label.padEnd(22)}  ${status}`);
  }
  console.log("└─");

  console.log("\n┌─ Total publishes in log (all-time, all channels):");
  console.log(`│  ${log.length} entries`);
  const todayEntries = log.filter((e) => tashkentDateOfIso(e.ts) === iso);
  console.log(`│  ${todayEntries.length} entries today`);
  console.log("└─");

  console.log("\n┌─ Recent stderr from cron logs (5 lines each, only if non-empty):");
  for (const s of SCHEDULE) {
    const errPath = `${LOGS_DIR}/tashkent-${s.rubric === "today" ? "today" : s.rubric === "old" ? "old" : s.rubric === "city-guide" ? "city-guide" : s.rubric === "analytics" ? "weekly-analytics" : s.rubric === "citizens" ? "citizens" : s.rubric === "morning" ? "morning" : s.rubric === "digest" ? "digest" : s.rubric === "weekend" ? "weekend" : s.rubric === "hero" ? "hero" : s.rubric === "lifehack" ? "lifehack" : s.rubric}.err.log`;
    const tail = readLastLines(errPath, 5);
    if (tail.length > 0 && tail.some((l) => l.trim().length > 0)) {
      console.log(`│  ${s.label} (${errPath.split("/").pop()}):`);
      for (const l of tail) if (l.trim()) console.log(`│    ${l}`);
    }
  }
  console.log("└─");
}

main();
