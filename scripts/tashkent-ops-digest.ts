/**
 * Weekly operations digest — posts a summary to the SMM team chat every
 * Monday morning so operators don't have to remember to ask «как мы там».
 *
 * What it summarises (last 7 days):
 *   - publishes per rubric (count, partial failures)
 *   - top-3 posts by views per channel (from engagement.db)
 *   - LLM/image spend (from cost.jsonl)
 *   - rotation-pool depletion warnings
 *   - moderation actions (from chat-moderator log)
 *
 * Schedule: launchd `com.cpr.tashkent-ops-digest`, Monday 08:30 Tashkent.
 * Posts to ALERTS_CHAT_ID (= SMM group).
 */

import { readFileSync, existsSync } from "node:fs";
import { Database } from "bun:sqlite";
import { ALERTS_CHAT_ID, SCRIPTS_DATA, readBotToken } from "./lib/config.ts";
import { markdownToMv2, sendMessageWithRetry } from "./lib/publish.ts";
import { CHANNELS } from "./lib/channels.ts";

const ENGAGEMENT_DB = "/Users/amirai/nanoclaw/plugins/chat-moderator/data/engagement.db";
const MODERATOR_LOG = "/Users/amirai/nanoclaw/logs/chat-moderator.out.log";

const POOLS = [
  { rubric: "lifehack",   file: "tashkent-lifehacks.json",      state: "tashkent-lifehack-state.json" },
  { rubric: "old",        file: "tashkent-old-places.json",     state: "tashkent-old-state.json" },
  { rubric: "citizens",   file: "tashkent-citizens-voice.json", state: "tashkent-citizens-state.json" },
  { rubric: "city-guide", file: "tashkent-city-guide.json",     state: "tashkent-city-guide-state.json" },
];

// ─── Helpers ───────────────────────────────────────────────────────────────

function loadJsonl<T = Record<string, unknown>>(path: string, cutoffMs: number): T[] {
  if (!existsSync(path)) return [];
  const out: T[] = [];
  for (const line of readFileSync(path, "utf8").split("\n")) {
    if (!line.trim()) continue;
    try {
      const e = JSON.parse(line);
      if (new Date(e.ts).getTime() >= cutoffMs) out.push(e as T);
    } catch {}
  }
  return out;
}

interface PublishEntry { ts: string; rubric: string; lang: string; chat_id: string; text_message_id?: number; photo_message_id?: number }
interface CostEntry    { ts: string; caller: string; provider: string; model: string; input_tokens?: number; output_tokens?: number; cost_usd: number }

function publishesByRubric(entries: PublishEntry[]): Map<string, number> {
  const counts = new Map<string, number>();
  // Count one PER rubric+ts+chat — but our log has 1 row per channel per publish,
  // so just count distinct (rubric, lang=ru) to get publish events.
  for (const e of entries) {
    if (e.lang !== "ru") continue;
    counts.set(e.rubric, (counts.get(e.rubric) ?? 0) + 1);
  }
  return counts;
}

interface TopPost { chat_id: string; channel: string; message_id: number; rubric: string; views: number; reactions: number; snippet: string }

function loadTopPostsByChannel(cutoffMs: number, limitPerChannel: number, snippets: Map<string, string>): TopPost[] {
  if (!existsSync(ENGAGEMENT_DB)) return [];
  const db = new Database(ENGAGEMENT_DB, { readonly: true });
  const sinceIso = new Date(cutoffMs).toISOString();
  // Latest snapshot per (channel_id, message_id)
  const rows = db.query<{ channel_id: string; message_id: number; rubric: string; views: number; reactions: number }, [string]>(`
    SELECT channel_id, message_id, rubric, max(views) AS views, max(reactions) AS reactions
    FROM post_metrics
    WHERE collected_at >= ?
    GROUP BY channel_id, message_id
  `).all(sinceIso);
  db.close();
  // Bucket by channel, take top N each.
  const out: TopPost[] = [];
  for (const ch of CHANNELS) {
    const here = rows
      .filter((r) => r.channel_id === ch.chatId)
      .sort((a, b) => (b.views ?? 0) - (a.views ?? 0))
      .slice(0, limitPerChannel)
      .map((r) => ({
        chat_id: r.channel_id,
        channel: ch.username,
        message_id: r.message_id,
        rubric: r.rubric,
        views: r.views ?? 0,
        reactions: r.reactions ?? 0,
        snippet: snippets.get(`${r.channel_id}:${r.message_id}`) ?? "",
      }));
    out.push(...here);
  }
  return out;
}

function snippetsFromPublishLog(entries: PublishEntry[]): Map<string, string> {
  const m = new Map<string, string>();
  for (const e of entries) {
    const mid = e.text_message_id ?? e.photo_message_id;
    if (mid !== undefined && (e as { snippet?: string }).snippet) {
      m.set(`${e.chat_id}:${mid}`, (e as { snippet?: string }).snippet ?? "");
    }
  }
  return m;
}

function totalCost(costs: CostEntry[]): number {
  return costs.reduce((s, c) => s + (c.cost_usd ?? 0), 0);
}

function costByCaller(costs: CostEntry[]): Map<string, number> {
  const m = new Map<string, number>();
  for (const c of costs) m.set(c.caller, (m.get(c.caller) ?? 0) + (c.cost_usd ?? 0));
  return m;
}

interface Pool { rubric: string; total: number; used: number; coverage: number }
function poolStatus(): Pool[] {
  const out: Pool[] = [];
  for (const p of POOLS) {
    try {
      const content = JSON.parse(readFileSync(`${SCRIPTS_DATA}/${p.file}`, "utf8"));
      const stateP = `${SCRIPTS_DATA}/${p.state}`;
      const state = existsSync(stateP) ? JSON.parse(readFileSync(stateP, "utf8")) : { used: {} };
      const total = (content.entries ?? []).length;
      const used = (content.entries ?? []).filter((e: { id: string }) => state.used?.[e.id]).length;
      out.push({ rubric: p.rubric, total, used, coverage: total > 0 ? used / total : 0 });
    } catch (err) {
      console.error(`pool ${p.rubric}: ${err instanceof Error ? err.message : err}`);
    }
  }
  return out;
}

function recentModerationCount(cutoffMs: number): { deletions: number; welcomes: number } {
  if (!existsSync(MODERATOR_LOG)) return { deletions: 0, welcomes: 0 };
  let deletions = 0, welcomes = 0;
  for (const line of readFileSync(MODERATOR_LOG, "utf8").split("\n")) {
    const m = line.match(/^\[(\S+)\]/);
    if (!m) continue;
    const ts = new Date(m[1]).getTime();
    if (Number.isNaN(ts) || ts < cutoffMs) continue;
    if (line.includes("DELETED")) deletions++;
    else if (line.includes("welcomed @")) welcomes++;
  }
  return { deletions, welcomes };
}

// ─── Render ────────────────────────────────────────────────────────────────

function fmtPct(n: number): string { return `${Math.round(n * 100)}%`; }
function fmtUsd(n: number): string { return `$${n.toFixed(2)}`; }

function buildDigestMd(args: {
  publishes: Map<string, number>;
  topPosts: TopPost[];
  totalSpend: number;
  spendByCaller: Map<string, number>;
  pools: Pool[];
  mod: { deletions: number; welcomes: number };
}): string {
  const lines: string[] = [];
  lines.push("📊 **Сводка по каналам за неделю**");
  lines.push("");

  // Publishes
  lines.push("**📰 Публикации**");
  if (args.publishes.size === 0) {
    lines.push("— нет данных");
  } else {
    for (const [rubric, n] of [...args.publishes.entries()].sort((a, b) => b[1] - a[1])) {
      lines.push(`• ${rubric} — ${n}`);
    }
  }
  lines.push("");

  // Top posts
  lines.push("**🌟 Топ-3 по просмотрам на канал**");
  if (args.topPosts.length === 0) {
    lines.push("— engagement-данных пока нет (соберутся в ближайшие 4 часа)");
  } else {
    const byChannel = new Map<string, TopPost[]>();
    for (const p of args.topPosts) {
      const arr = byChannel.get(p.channel) ?? [];
      arr.push(p);
      byChannel.set(p.channel, arr);
    }
    for (const [ch, posts] of byChannel) {
      lines.push(`_@${ch}_`);
      for (const p of posts.slice(0, 3)) {
        lines.push(`• [${p.rubric}] ${p.views} views · ${p.reactions} ❤️ — ${p.snippet}`);
      }
    }
  }
  lines.push("");

  // Pools
  lines.push("**🗂 Запасы контента**");
  for (const p of args.pools) {
    const marker = p.coverage >= 0.9 ? " ⚠️" : "";
    lines.push(`• ${p.rubric}: ${p.used}/${p.total} (${fmtPct(p.coverage)})${marker}`);
  }
  lines.push("");

  // Spend
  lines.push(`**💰 Расходы за неделю: ${fmtUsd(args.totalSpend)}**`);
  const callerEntries = [...args.spendByCaller.entries()].sort((a, b) => b[1] - a[1]);
  for (const [c, s] of callerEntries) {
    lines.push(`• ${c}: ${fmtUsd(s)}`);
  }
  lines.push("");

  // Moderation
  lines.push("**🛡 Модерация**");
  lines.push(`• Welcome'ов: ${args.mod.welcomes}`);
  lines.push(`• Удалений спама: ${args.mod.deletions}`);
  lines.push("");

  lines.push("_Сгенерировано Amir AI · CPR Media Lab · понедельник 08:30 Ташкент_");
  return lines.join("\n");
}

// ─── Main ──────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  console.log(`[${new Date().toISOString()}] tashkent-ops-digest starting`);
  const cutoff = Date.now() - 7 * 86400_000;

  const publishes = loadJsonl<PublishEntry>(`${SCRIPTS_DATA}/published-posts.jsonl`, cutoff);
  const costs    = loadJsonl<CostEntry>(`${SCRIPTS_DATA}/cost.jsonl`, cutoff);

  const md = buildDigestMd({
    publishes: publishesByRubric(publishes),
    topPosts: loadTopPostsByChannel(cutoff, 3, snippetsFromPublishLog(publishes)),
    totalSpend: totalCost(costs),
    spendByCaller: costByCaller(costs),
    pools: poolStatus(),
    mod: recentModerationCount(cutoff),
  });

  if (process.env.DRY_RUN === "1") {
    console.log("\n--- DIGEST PREVIEW ---");
    console.log(md);
    return;
  }

  const token = readBotToken();
  const mv2 = await markdownToMv2(md);
  const mid = await sendMessageWithRetry(token, ALERTS_CHAT_ID, mv2.slice(0, 4096));
  console.log(`✅ posted to ${ALERTS_CHAT_ID}, message_id=${mid}`);
}

main().catch((err) => { console.error("fatal:", err); process.exit(1); });
