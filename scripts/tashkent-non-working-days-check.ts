/**
 * Weekly check for changes to Uzbekistan's official non-working-days calendar.
 *
 * Fetches `my.gov.uz/ru/day-off`, parses out the year's rest periods, and
 * diffs against `tashkent-non-working-days.json`. If the next-year calendar
 * has appeared (e.g. the December decree for next year), or any current-year
 * dates have changed (e.g. religious holiday confirmation), the script
 * notifies the admin DM via Telegram bot.
 *
 * Does NOT auto-modify the JSON — the calendar is too critical to silently
 * patch. The operator pastes the decree into the SMM agent group, which
 * updates the JSON via Edit.
 *
 * Schedule: launchd weekly. The decree typically lands in late December,
 * so a Sunday check is fine.
 */

import { readFileSync } from "node:fs";

const NANOCLAW_ENV   = process.env.NANOCLAW_ENV   ?? "/Users/amirai/nanoclaw/.env";
const OPENROUTER_ENV = process.env.OPENROUTER_ENV ?? "/Users/amirai/.nanoclaw-secrets/openrouter/.env";
const SCRIPTS_DATA   = process.env.SCRIPTS_DATA   ?? "/Users/amirai/nanoclaw/scripts/data";

// Reports go to the «CPR — Tashkent Today SMM» group, not personal DM.
const ALERTS_CHAT_ID = process.env.ALERTS_CHAT_ID ?? "-5155689842";
const SOURCE_URL = "https://my.gov.uz/ru/day-off";
const MODEL = "anthropic/claude-haiku-4.5";

function readBotToken(): string {
  const m = readFileSync(NANOCLAW_ENV, "utf8").match(/^TELEGRAM_BOT_TOKEN=(\S+)/m);
  if (!m) throw new Error("TELEGRAM_BOT_TOKEN not set");
  return m[1];
}
function readOpenRouterKey(): string | null {
  try {
    const m = readFileSync(OPENROUTER_ENV, "utf8").match(/^OPENROUTER_API_KEY=(\S+)/m);
    return m ? m[1] : null;
  } catch { return null; }
}

interface YearConfig {
  rest_days?: string[];
  work_days?: string[];
  long_weekends?: Array<{ name: string; start: string; days: number }>;
}

function loadStoredYears(): Record<string, YearConfig> {
  try { return JSON.parse(readFileSync(`${SCRIPTS_DATA}/tashkent-non-working-days.json`, "utf8")); }
  catch { return {}; }
}

async function fetchSourceHtml(): Promise<string> {
  const res = await fetch(SOURCE_URL, {
    headers: {
      "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) tashkent-channels-monitor/1.0",
      "accept-language": "ru,en;q=0.8",
    },
  });
  if (!res.ok) throw new Error(`fetch ${SOURCE_URL}: HTTP ${res.status}`);
  return res.text();
}

/**
 * What we extract from the source: just the named long-weekend clusters
 * (e.g. "New Year", "Navruz + Ramazon hayit", "Qurbon hayit", etc.). This
 * matches the `long_weekends` list in our JSON and is the high-signal
 * surface — small, easy to diff, and exactly what changes year-to-year.
 */
interface ParsedYear {
  year: number;
  long_weekends: Array<{ name: string; start: string; days: number }>;
}

function compactHtml(html: string): string {
  return html
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, " ")
    .replace(/<noscript\b[^>]*>[\s\S]*?<\/noscript>/gi, " ")
    .replace(/<svg\b[^>]*>[\s\S]*?<\/svg>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

async function parseHtmlWithLlm(html: string, year: number, key: string): Promise<ParsedYear | null> {
  const compacted = compactHtml(html);
  // Cap at 500KB — fits all 12 months of calendar markup in Haiku's context.
  const trimmed = compacted.slice(0, 500000);
  console.log(`  compacted ${html.length} → ${compacted.length} bytes (using ${trimmed.length})`);
  const prompt = `You are reading the Uzbekistan government calendar page my.gov.uz/ru/day-off. Extract the named long-weekend clusters for year ${year} only.

Source HTML (truncated):
${trimmed}

A "long weekend cluster" is a run of 3+ consecutive non-working days that includes at least one official holiday. Examples: "New Year" (Jan 1-4), "Navruz + Ramazon hayit" (Mar 20-23), "Qurbon hayit" (May 27-31), "Independence Day" (Aug 29-Sep 1).

Return JSON ONLY (no markdown fence):
{
  "year": ${year},
  "long_weekends": [
    { "name": "<short name in English or transliterated>", "start": "YYYY-MM-DD", "days": <int> },
    ...
  ]
}

Rules:
- Only year ${year}. Skip other years.
- Return EMPTY array if the page has no calendar data for ${year} (e.g. next year's decree not yet published).
- Names should be short identifiers, not full sentences.
- "days" is the total count of consecutive non-working days in the cluster.`;

  const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      model: MODEL,
      max_tokens: 8000,
      messages: [{ role: "user", content: prompt }],
      response_format: { type: "json_object" },
    }),
  });
  if (!res.ok) { console.error(`LLM HTTP ${res.status}`); return null; }
  const body = await res.json();
  let text = (body.choices?.[0]?.message?.content ?? "").trim();
  // Strip any code fence variants the model emits despite response_format.
  text = text.replace(/^`+\s*(?:json)?\s*\n?/i, "").replace(/\n?`+\s*$/g, "").trim();
  // Pull out first {...} if the model wrapped anything around it.
  const firstBrace = text.indexOf("{");
  const lastBrace = text.lastIndexOf("}");
  if (firstBrace > 0 || lastBrace < text.length - 1) {
    if (firstBrace !== -1 && lastBrace !== -1 && lastBrace > firstBrace) {
      text = text.slice(firstBrace, lastBrace + 1);
    }
  }
  try {
    const parsed = JSON.parse(text);
    if (parsed.year === year && Array.isArray(parsed.long_weekends)) {
      return parsed;
    }
    console.error(`LLM parsed but wrong shape for ${year}: ${text.slice(0, 200)}`);
    return null;
  } catch (e) {
    console.error("LLM parse error:", e instanceof Error ? e.message : e);
    console.error(`First 300 chars: ${text.slice(0, 300)}`);
    return null;
  }
}

function diffYear(stored: YearConfig | undefined, parsed: ParsedYear): {
  newClusters: string[]; movedClusters: string[]; missingClusters: string[];
} {
  const storedByStart = new Map<string, { name: string; days: number }>();
  for (const lw of stored?.long_weekends ?? []) {
    storedByStart.set(lw.start, { name: lw.name, days: lw.days });
  }
  const parsedByStart = new Map<string, { name: string; days: number }>();
  for (const lw of parsed.long_weekends) {
    parsedByStart.set(lw.start, { name: lw.name, days: lw.days });
  }
  const newClusters: string[] = [];
  const movedClusters: string[] = [];
  for (const [start, p] of parsedByStart) {
    const s = storedByStart.get(start);
    if (!s) newClusters.push(`${p.name} starts ${start} (${p.days} days)`);
    else if (s.days !== p.days) movedClusters.push(`${p.name} starting ${start}: was ${s.days} days, now ${p.days} days`);
  }
  const missingClusters: string[] = [];
  for (const [start, s] of storedByStart) {
    if (!parsedByStart.has(start)) missingClusters.push(`${s.name} (was ${start}, ${s.days} days)`);
  }
  return { newClusters, movedClusters, missingClusters };
}

async function notifyAdmin(token: string, text: string): Promise<void> {
  const res = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: ALERTS_CHAT_ID, text, disable_web_page_preview: false }),
  });
  const body = await res.json();
  if (!body.ok) console.error(`notifyAdmin failed: ${body.error_code} ${body.description}`);
}

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] non-working-days check`);
  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const stored = loadStoredYears();
  const html = await fetchSourceHtml();
  console.log(`Fetched ${html.length} bytes from ${SOURCE_URL}`);

  const currentYear = new Date().getUTCFullYear();
  const nextYear = currentYear + 1;
  const findings: string[] = [];

  for (const year of [currentYear, nextYear]) {
    const parsed = await parseHtmlWithLlm(html, year, orKey);
    if (!parsed) {
      console.log(`${year}: LLM parse failed — skipping`);
      continue;
    }
    if (parsed.long_weekends.length === 0) {
      console.log(`${year}: no long weekends extracted — likely not yet published`);
      // Notify if we expected data for an upcoming year that's empty
      const storedYear = stored[String(year)];
      if (storedYear && (storedYear.long_weekends?.length ?? 0) > 0) {
        findings.push(`📅 *${year}* — source page now shows NO long weekends (we have ${storedYear.long_weekends?.length} stored). Page change or scrape failure?\n  Source: ${SOURCE_URL}`);
      }
      continue;
    }
    const storedYear = stored[String(year)];
    const diff = diffYear(storedYear, parsed);
    console.log(`${year}: parsed ${parsed.long_weekends.length} long weekends`);
    for (const lw of parsed.long_weekends) console.log(`    • ${lw.name}: ${lw.start} (${lw.days}d)`);

    const hasChange = diff.newClusters.length || diff.movedClusters.length || diff.missingClusters.length;
    if (!storedYear || (storedYear.long_weekends?.length ?? 0) === 0) {
      // Year has no stored data yet — fresh decree appeared.
      findings.push(`📅 *${year}* — calendar has appeared (we had no data stored for ${year}).\n  Long weekends:\n${parsed.long_weekends.map((lw) => `    • ${lw.name}: ${lw.start} (${lw.days}d)`).join("\n")}\n  Source: ${SOURCE_URL}`);
    } else if (hasChange) {
      const lines = [`📅 *${year}* — calendar drifted from stored:`];
      if (diff.newClusters.length)     lines.push(`  • NEW cluster: ${diff.newClusters.join("; ")}`);
      if (diff.movedClusters.length)   lines.push(`  • CHANGED: ${diff.movedClusters.join("; ")}`);
      if (diff.missingClusters.length) lines.push(`  • REMOVED: ${diff.missingClusters.join("; ")}`);
      lines.push(`  Source: ${SOURCE_URL}`);
      findings.push(lines.join("\n"));
    }
  }

  if (findings.length === 0) {
    console.log("No changes detected — calendar in sync.");
    return;
  }

  const message = `🗓 Uzbekistan non-working-days check\n\n${findings.join("\n\n")}\n\nReview the source and update tashkent-non-working-days.json (via SMM agent or directly).`;
  console.log("\n=== Notifying admin ===\n" + message);

  if (process.env.DRY_RUN === "1") {
    console.log("\n(dry run — not sending)");
    return;
  }
  const token = readBotToken();
  await notifyAdmin(token, message);
}

main().catch((err) => { console.error("fatal:", err); process.exit(1); });
