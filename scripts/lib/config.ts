/**
 * Centralized config: paths, secret readers, alert destination.
 *
 * Every rubric script reads the same env defaults — keep them here so a
 * deployment-change is a one-file edit.
 */
import { readFileSync } from "node:fs";

export const NANOCLAW_ENV   = process.env.NANOCLAW_ENV   ?? "/Users/amirai/nanoclaw/.env";
export const OPENROUTER_ENV = process.env.OPENROUTER_ENV ?? "/Users/amirai/.nanoclaw-secrets/openrouter/.env";
export const NANOCLAW_DIST  = process.env.NANOCLAW_DIST  ?? "/Users/amirai/nanoclaw/dist";
export const SCRIPTS_DATA   = process.env.SCRIPTS_DATA   ?? "/Users/amirai/nanoclaw/scripts/data";
export const ANALYTICS_DB   = process.env.ANALYTICS_DB   ?? "/Users/amirai/nanoclaw/plugins/cpr-media-analytics/data/cpr_analytics.db";

/** Alert/report destination for channel-ops — defaults to the SMM group. */
export const ALERTS_CHAT_ID = process.env.ALERTS_CHAT_ID ?? "-5155689842";

export function readBotToken(): string {
  const m = readFileSync(NANOCLAW_ENV, "utf8").match(/^TELEGRAM_BOT_TOKEN=(\S+)/m);
  if (!m) throw new Error("TELEGRAM_BOT_TOKEN not set in " + NANOCLAW_ENV);
  return m[1];
}

export function readOpenRouterKey(): string | null {
  try {
    const m = readFileSync(OPENROUTER_ENV, "utf8").match(/^OPENROUTER_API_KEY=(\S+)/m);
    return m ? m[1] : null;
  } catch { return null; }
}
