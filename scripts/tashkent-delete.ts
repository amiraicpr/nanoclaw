/**
 * Retract previously-published rubric posts via Telegram Bot API.
 *
 * Reads the JSONL publish log written by each rubric script and
 * deletes the photo+text messages from all three channels for the
 * selected entries.
 *
 * Selection modes (mutually exclusive):
 *   --last N           — delete the last N publish events (default 1)
 *   --rubric NAME      — delete the most recent publish of NAME
 *   --since ISO        — delete everything published at or after ISO timestamp
 *   --message-id MID   — delete one specific message id (across all channels in log)
 *
 * Modifiers:
 *   --dry-run          — print plan, don't call Telegram
 *   --channel ru|uz|en — limit to one channel
 *
 * Note: a "publish event" here means «one rubric × one channel» (since
 * the log writes one line per channel). `--last 1` deletes one
 * channel-event. To remove a full rubric across all 3 channels, use
 * `--rubric NAME` (it deletes the most recent group of 3 matching the
 * same rubric).
 *
 * Examples:
 *   bun run tashkent-delete.ts --rubric lifehack             # all 3 channels of last lifehack
 *   bun run tashkent-delete.ts --rubric morning --channel ru # RU only of last morning
 *   bun run tashkent-delete.ts --last 6 --dry-run            # plan a 6-event retraction
 */
import { readFileSync } from "node:fs";
import { logPath, type PublishEntry } from "./lib/publish-log.ts";

const NANOCLAW_ENV = process.env.NANOCLAW_ENV ?? "/Users/amirai/nanoclaw/.env";

function readBotToken(): string {
  const m = readFileSync(NANOCLAW_ENV, "utf8").match(/^TELEGRAM_BOT_TOKEN=(\S+)/m);
  if (!m) throw new Error("TELEGRAM_BOT_TOKEN not set");
  return m[1];
}

function loadLog(): PublishEntry[] {
  try {
    const raw = readFileSync(logPath(), "utf8");
    return raw.split("\n").filter(Boolean).map((line) => JSON.parse(line) as PublishEntry);
  } catch {
    return [];
  }
}

interface Args {
  last?: number;
  rubric?: string;
  since?: string;
  messageId?: number;
  channel?: string;
  dryRun: boolean;
}

function parseArgs(argv: string[]): Args {
  const out: Args = { dryRun: false };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    const v = argv[i + 1];
    switch (k) {
      case "--last":       out.last = parseInt(v, 10); i++; break;
      case "--rubric":     out.rubric = v; i++; break;
      case "--since":      out.since = v; i++; break;
      case "--message-id": out.messageId = parseInt(v, 10); i++; break;
      case "--channel":    out.channel = v; i++; break;
      case "--dry-run":    out.dryRun = true; break;
    }
  }
  return out;
}

function selectEntries(log: PublishEntry[], args: Args): PublishEntry[] {
  let filtered = log;
  if (args.channel) filtered = filtered.filter((e) => e.lang === args.channel);

  if (args.messageId !== undefined) {
    return filtered.filter((e) =>
      e.photo_message_id === args.messageId || e.text_message_id === args.messageId
    );
  }
  if (args.since) {
    const cutoff = new Date(args.since).getTime();
    return filtered.filter((e) => new Date(e.ts).getTime() >= cutoff);
  }
  if (args.rubric) {
    // Most recent group of channels matching the rubric — find the latest
    // ts for that rubric, then take all entries within 5 min of it.
    const matching = filtered.filter((e) => e.rubric === args.rubric);
    if (matching.length === 0) return [];
    const latestTs = Math.max(...matching.map((e) => new Date(e.ts).getTime()));
    return matching.filter((e) => latestTs - new Date(e.ts).getTime() <= 5 * 60 * 1000);
  }
  // Default: --last N (default 1)
  const n = args.last ?? 1;
  return filtered.slice(-n);
}

async function deleteMessage(token: string, chatId: string, messageId: number): Promise<boolean> {
  const res = await fetch(`https://api.telegram.org/bot${token}/deleteMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, message_id: messageId }),
  });
  const body = await res.json();
  if (!body.ok) {
    console.error(`  ✗ delete failed ${chatId}/${messageId}: ${body.error_code} ${body.description}`);
    return false;
  }
  return true;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const log = loadLog();
  if (log.length === 0) {
    console.error("Publish log is empty — nothing to delete.");
    process.exit(1);
  }

  const targets = selectEntries(log, args);
  if (targets.length === 0) {
    console.error("No entries matched the selection.");
    process.exit(1);
  }

  console.log(`Selected ${targets.length} entries:`);
  for (const e of targets) {
    const mids = [e.photo_message_id, e.text_message_id].filter((x) => x !== undefined).join(",");
    console.log(`  ${e.ts} [${e.rubric}] @${e.username} (lang=${e.lang}) mids=[${mids}] — ${e.snippet ?? ""}`);
  }

  if (args.dryRun) {
    console.log("\n(dry run — no Telegram calls made)");
    return;
  }

  const token = readBotToken();
  let total = 0;
  let succeeded = 0;
  for (const e of targets) {
    if (e.text_message_id !== undefined) {
      total++;
      if (await deleteMessage(token, e.chat_id, e.text_message_id)) succeeded++;
    }
    if (e.photo_message_id !== undefined) {
      total++;
      if (await deleteMessage(token, e.chat_id, e.photo_message_id)) succeeded++;
    }
  }
  console.log(`\nDeleted ${succeeded}/${total} messages.`);
}

main().catch((err) => { console.error("fatal:", err); process.exit(1); });
