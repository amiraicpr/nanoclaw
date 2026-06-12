/**
 * Append-only log of every published rubric post.
 *
 * Each line is a JSON record describing one message that landed in one
 * channel. Used by `tashkent-delete.ts` to look up message_ids when an
 * operator asks to retract a post.
 *
 * Location: `<SCRIPTS_DATA>/published-posts.jsonl`.
 *
 * Why JSONL: append-only, no read-modify-write, safe under concurrent
 * cron + container access.
 */
import { appendFileSync } from "node:fs";

export interface PublishEntry {
  /** ISO timestamp of when the post landed */
  ts: string;
  /** Rubric short id: "morning", "digest", "lifehack", etc. */
  rubric: string;
  /** Language of the channel: "ru" | "uz" | "en" */
  lang: string;
  /** Channel username (without @) for human-readability */
  username: string;
  /** Bot API chat_id, e.g. "-1003508120976" */
  chat_id: string;
  /** Message id of the photo (omit if no image) */
  photo_message_id?: number;
  /** Message id of the text body */
  text_message_id?: number;
  /** ~80 char snippet of the text, for human inspection */
  snippet?: string;
}

function logPath(): string {
  const dir = process.env.SCRIPTS_DATA ?? "/Users/amirai/nanoclaw/scripts/data";
  return `${dir}/published-posts.jsonl`;
}

export function appendPublish(entry: PublishEntry): void {
  const line = JSON.stringify(entry) + "\n";
  try {
    appendFileSync(logPath(), line);
  } catch (err) {
    // Logging failure must NEVER stop a publish — the post is already live.
    console.error("publish-log append failed:", err instanceof Error ? err.message : err);
  }
}

export { logPath };
