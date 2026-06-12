/**
 * Chat Moderator daemon — generic, config-driven version.
 *
 * Reads a JSON config (path via env `CHAT_MODERATOR_CONFIG` or first argv),
 * then performs three concurrent responsibilities on the configured
 * Telegram discussion groups using an MTKruto userbot session:
 *
 *   1. Welcome new members (auto-deleted greeting).
 *   2. Hybrid moderation: regex spam patterns → optional LLM fallback.
 *   3. Engagement collector: periodic poll of views/forwards/reactions.
 *
 * Logs go to stdout/stderr (launchd captures to log files).
 *
 * Designed to run forever under a process supervisor (launchd KeepAlive).
 */

import { readFileSync, existsSync } from "node:fs";
import { Database } from "bun:sqlite";
import { Client, StorageLocalStorage, transportProviderWebSocket } from "@mtkruto/node";

// ─── Config schema (loaded from JSON) ──────────────────────────────────────

interface ModConfig {
  userbot: { session_dir: string; env_file: string; api_id_env: string; api_hash_env: string };
  alerts:  { env_file: string; bot_token_env: string; chat_id: string };
  openrouter?: { env_file: string; env_var: string; model?: string };
  discussion_groups: Array<{
    chat_id: string;
    label?: string;
    lang: string;
    welcome_template: string;
    welcome_autodelete_seconds: number;
    moderation: { enabled: boolean; llm_fallback: boolean; llm_min_chars: number };
  }>;
  spam_patterns: Array<{ id: string; pattern: string; flags?: string; reason: string }>;
  engagement?: {
    enabled: boolean;
    db_path: string;
    interval_seconds: number;
    first_run_delay_seconds?: number;
    channels: Array<{
      chat_id: string;
      label?: string;
      publish_log_path: string;
      lang_filter?: string;
      lookback_days?: number;
      max_posts?: number;
    }>;
  };
}

function loadConfig(): ModConfig {
  const path = process.env.CHAT_MODERATOR_CONFIG ?? process.argv[2];
  if (!path) { console.error("config path required (env CHAT_MODERATOR_CONFIG or first argv)"); process.exit(1); }
  if (!existsSync(path)) { console.error(`config not found: ${path}`); process.exit(1); }
  return JSON.parse(readFileSync(path, "utf8")) as ModConfig;
}

function readEnvVar(envFile: string, varName: string): string | null {
  try {
    const m = readFileSync(envFile, "utf8").match(new RegExp(`^${varName}=(\\S+)`, "m"));
    return m ? m[1] : null;
  } catch { return null; }
}

// ─── Logging ───────────────────────────────────────────────────────────────

const log = (msg: string) => console.log(`[${new Date().toISOString()}] ${msg}`);
const logErr = (msg: string) => console.error(`[${new Date().toISOString()}] ${msg}`);

// ─── Alerts (Bot API sendMessage to an ops chat) ───────────────────────────

async function notifyAlerts(botToken: string, alertsChatId: string, text: string): Promise<void> {
  try {
    await fetch(`https://api.telegram.org/bot${botToken}/sendMessage`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: alertsChatId, text, disable_web_page_preview: true }),
    });
  } catch (err) {
    logErr(`notifyAlerts failed: ${err instanceof Error ? err.message : err}`);
  }
}

// ─── LLM fallback moderation ───────────────────────────────────────────────

interface LlmVerdict { verdict: "ok" | "spam"; reason: string }

async function llmModerate(text: string, lang: string, orKey: string, model: string): Promise<LlmVerdict | null> {
  const prompt = `You are a content moderator for a Telegram discussion group (language: ${lang}). Reader comments should be:
- Warm and human
- About the channel topic, personal experience
- NOT spam (investment pyramids, sketchy bots, mass-DM)
- NOT political manifestos
- NOT religious campaigning (the channel is secular-brand)
- NOT explicit/adult
- NOT pure advertising

Classify this message:
"""${text.slice(0, 1500)}"""

Return JSON only: {"verdict": "ok" | "spam", "reason": "<short reason>"}

When in doubt → "ok". Be permissive — genuine conversation is precious.`;
  try {
    const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: { Authorization: `Bearer ${orKey}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        model, max_tokens: 200,
        messages: [{ role: "user", content: prompt }],
        response_format: { type: "json_object" },
      }),
    });
    if (!res.ok) return null;
    const body = await res.json();
    let txt = (body.choices?.[0]?.message?.content ?? "").trim()
      .replace(/^`+\s*(?:json)?\s*\n?/i, "").replace(/\n?`+\s*$/g, "").trim();
    const parsed = JSON.parse(txt);
    if ((parsed.verdict === "ok" || parsed.verdict === "spam") && typeof parsed.reason === "string") {
      return parsed as LlmVerdict;
    }
  } catch (err) {
    logErr(`llmModerate: ${err instanceof Error ? err.message : err}`);
  }
  return null;
}

// ─── Engagement collector ──────────────────────────────────────────────────

interface PublishedLogEntry {
  ts: string; rubric: string; lang: string; chat_id: string;
  text_message_id?: number; photo_message_id?: number;
}

function loadRecentPublishedPosts(path: string, langFilter: string | undefined, lookbackDays: number): PublishedLogEntry[] {
  if (!existsSync(path)) return [];
  const cutoff = Date.now() - lookbackDays * 86400_000;
  const out: PublishedLogEntry[] = [];
  for (const line of readFileSync(path, "utf8").split("\n")) {
    if (!line.trim()) continue;
    try {
      const e = JSON.parse(line) as PublishedLogEntry;
      if (langFilter && e.lang !== langFilter) continue;
      if (new Date(e.ts).getTime() >= cutoff) out.push(e);
    } catch {}
  }
  return out;
}

function openEngagementDb(path: string): Database {
  const db = new Database(path);
  db.exec(`
    CREATE TABLE IF NOT EXISTS post_metrics (
      channel_id   TEXT NOT NULL,
      message_id   INTEGER NOT NULL,
      collected_at TEXT NOT NULL,
      rubric       TEXT,
      views        INTEGER,
      forwards     INTEGER,
      reactions    INTEGER,
      PRIMARY KEY (channel_id, message_id, collected_at)
    );
    CREATE INDEX IF NOT EXISTS idx_post_metrics_channel ON post_metrics(channel_id, message_id);
  `);
  return db;
}

async function collectEngagementOnce(client: Client, cfg: NonNullable<ModConfig["engagement"]>): Promise<void> {
  log("engagement-collector tick");
  const db = openEngagementDb(cfg.db_path);
  const collectedAt = new Date().toISOString();
  const stmt = db.prepare(`INSERT OR REPLACE INTO post_metrics (channel_id, message_id, collected_at, rubric, views, forwards, reactions) VALUES (?, ?, ?, ?, ?, ?, ?)`);
  let total = 0;
  for (const ch of cfg.channels) {
    const posts = loadRecentPublishedPosts(ch.publish_log_path, ch.lang_filter, ch.lookback_days ?? 30)
      .filter((p) => p.chat_id === ch.chat_id)
      .sort((a, b) => new Date(b.ts).getTime() - new Date(a.ts).getTime())
      .slice(0, ch.max_posts ?? 50);
    const messageIds = posts.map((p) => p.text_message_id ?? p.photo_message_id).filter((m): m is number => typeof m === "number");
    if (messageIds.length === 0) continue;
    try {
      // MTKruto's getMessages wants a number for chat IDs (or '@username') — a
      // string like "-1003508120976" is treated as a username and rejected.
      const peerId = Number(ch.chat_id);
      const messages = await client.getMessages(peerId, messageIds);
      for (const m of messages) {
        const orig = posts.find((p) => p.text_message_id === m.id || p.photo_message_id === m.id);
        if (!orig) continue;
        const views = (m as { views?: number }).views ?? null;
        // MTKruto exposes the forwards count as `forwards`, not `forwardCount`.
        const forwards = (m as { forwards?: number }).forwards ?? null;
        const reactionsArr = (m as { reactions?: Array<{ count: number }> }).reactions ?? [];
        const reactions = reactionsArr.reduce((s, r) => s + (r.count ?? 0), 0);
        stmt.run(ch.chat_id, m.id, collectedAt, orig.rubric, views, forwards, reactions);
        total++;
      }
    } catch (err) {
      logErr(`engagement: getMessages ${ch.chat_id} (${ch.label}) failed: ${err instanceof Error ? err.message : err}`);
    }
  }
  db.close();
  log(`engagement-collector: wrote ${total} rows at ${collectedAt}`);
}

// ─── Main ──────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  const cfg = loadConfig();
  log(`chat-moderator daemon starting (config: ${process.env.CHAT_MODERATOR_CONFIG ?? process.argv[2]})`);

  const apiId   = readEnvVar(cfg.userbot.env_file, cfg.userbot.api_id_env);
  const apiHash = readEnvVar(cfg.userbot.env_file, cfg.userbot.api_hash_env);
  if (!apiId || !apiHash) { logErr(`userbot api id/hash missing in ${cfg.userbot.env_file}`); process.exit(1); }

  const botToken = readEnvVar(cfg.alerts.env_file, cfg.alerts.bot_token_env);
  if (!botToken) { logErr(`bot token missing in ${cfg.alerts.env_file}`); process.exit(1); }

  const orKey = cfg.openrouter ? readEnvVar(cfg.openrouter.env_file, cfg.openrouter.env_var) : null;
  const orModel = cfg.openrouter?.model ?? "anthropic/claude-haiku-4.5";
  if (cfg.openrouter && !orKey) logErr("openrouter configured but key missing — LLM fallback disabled");

  // Compile patterns once.
  const compiledPatterns = cfg.spam_patterns.map((p) => ({
    id: p.id, reason: p.reason, re: new RegExp(p.pattern, p.flags ?? "u"),
  }));

  const groupByChatId = new Map(cfg.discussion_groups.map((g) => [g.chat_id, g]));
  const discussionChatIds = new Set(groupByChatId.keys());

  const client = new Client({
    storage: new StorageLocalStorage(cfg.userbot.session_dir),
    apiId: Number(apiId),
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });
  await client.connect();
  const me = await client.getMe();
  log(`connected as @${me.username} (id ${me.id})`);

  // ── Welcome handler ────────────────────────────────────────────────────
  const welcomeTimers = new Map<string, ReturnType<typeof setTimeout>>();

  client.on("chatMember", async (ctx) => {
    try {
      const u = ctx.chatMember;
      const chatId = String(u.chat.id);
      const group = groupByChatId.get(chatId);
      if (!group) return;
      const newStatus = u.newChatMember?.status;
      const oldStatus = u.oldChatMember?.status;
      if (newStatus !== "member" || oldStatus === "member") return;
      const user = u.newChatMember?.user;
      if (!user || user.isBot) return;

      const mention = user.username ? `@${user.username}` : `[${user.firstName || "друг"}](tg://user?id=${user.id})`;
      const text = group.welcome_template.replace("{mention}", mention);
      const sent = await client.sendMessage(chatId, text, { parseMode: "Markdown" });
      log(`welcomed @${user.username ?? user.firstName} in ${group.label ?? chatId}, message_id=${sent.id}`);

      const delay = group.welcome_autodelete_seconds * 1000;
      if (delay > 0) {
        const key = `${chatId}/${sent.id}`;
        welcomeTimers.set(key, setTimeout(async () => {
          try { await client.deleteMessages(chatId, [sent.id]); welcomeTimers.delete(key); }
          catch (err) { logErr(`auto-delete welcome ${key}: ${err instanceof Error ? err.message : err}`); }
        }, delay));
      }
    } catch (err) {
      logErr(`chatMember handler: ${err instanceof Error ? err.message : err}`);
    }
  });

  // ── Moderation handler ─────────────────────────────────────────────────
  client.on("message", async (ctx) => {
    try {
      const msg = ctx.message;
      const chatId = String(msg.chat.id);
      const group = groupByChatId.get(chatId);
      if (!group || !group.moderation.enabled) return;
      const senderUserId = (msg as { from?: { id: number; isBot?: boolean } }).from?.id;
      if (!senderUserId || senderUserId === me.id) return;
      const text = (msg as { text?: string; caption?: string }).text ?? (msg as { caption?: string }).caption ?? "";
      if (!text) return;

      // Step 1: regex
      let reason: string | null = null;
      for (const p of compiledPatterns) {
        if (p.re.test(text)) { reason = `${p.id}: ${p.reason}`; break; }
      }
      // Step 2: LLM fallback
      if (!reason && group.moderation.llm_fallback && orKey && text.length >= group.moderation.llm_min_chars) {
        const verdict = await llmModerate(text, group.lang, orKey, orModel);
        if (verdict?.verdict === "spam") reason = `llm: ${verdict.reason}`;
      }
      if (!reason) return;

      try {
        await client.deleteMessages(chatId, [msg.id]);
        log(`DELETED ${chatId}/${msg.id} reason="${reason}" text="${text.slice(0, 80)}"`);
        await notifyAlerts(botToken, cfg.alerts.chat_id,
          `🛡 Moderation: удалено сообщение в ${group.label ?? chatId} от user_id ${senderUserId}\nПричина: ${reason}\nТекст: ${text.slice(0, 200)}`);
      } catch (err) {
        logErr(`delete ${chatId}/${msg.id}: ${err instanceof Error ? err.message : err}`);
      }
    } catch (err) {
      logErr(`message handler: ${err instanceof Error ? err.message : err}`);
    }
  });

  // ── Engagement collector ───────────────────────────────────────────────
  if (cfg.engagement?.enabled) {
    const ec = cfg.engagement;
    const tick = async () => {
      try { await collectEngagementOnce(client, ec); }
      catch (err) { logErr(`engagement-collector: ${err instanceof Error ? err.message : err}`); }
    };
    setTimeout(tick, (ec.first_run_delay_seconds ?? 30) * 1000);
    setInterval(tick, ec.interval_seconds * 1000);
  }

  log(`daemon ready — listening on ${discussionChatIds.size} discussion groups, moderation: ${cfg.discussion_groups.filter((g) => g.moderation.enabled).length} enabled, engagement: ${cfg.engagement?.enabled ? "on" : "off"}`);
  setInterval(() => log("heartbeat: alive"), 30 * 60_000);
}

main().catch(async (err) => {
  logErr(`fatal: ${err instanceof Error ? err.stack ?? err.message : err}`);
  process.exit(1);
});
