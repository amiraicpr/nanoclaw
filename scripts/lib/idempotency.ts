/**
 * Daily idempotency helper for rubric scripts.
 *
 * Each rubric that publishes once per day uses one state file keyed by
 * Tashkent calendar date. On run:
 *   - load state
 *   - check whether today's date is already marked published
 *   - if yes (and FORCE!=1), exit gracefully
 *   - on success, mark the date + save
 */

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { SCRIPTS_DATA } from "./config.ts";

export interface DailyState { last_published: Record<string, string> }   // YYYY-MM-DD → ISO ts

export function tashkentIso(date: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Tashkent" }).format(date);
}

export function loadDailyState(filename: string): DailyState {
  const path = `${SCRIPTS_DATA}/${filename}`;
  if (!existsSync(path)) return { last_published: {} };
  try { return JSON.parse(readFileSync(path, "utf8")) as DailyState; }
  catch { return { last_published: {} }; }
}

export function saveDailyState(filename: string, s: DailyState): void {
  writeFileSync(`${SCRIPTS_DATA}/${filename}`, JSON.stringify(s, null, 2));
}

/**
 * If today is already marked published AND FORCE!=1, return true to signal
 * the caller should skip. Caller is responsible for calling
 * `markPublishedToday()` after a successful run.
 */
export function alreadyPublishedToday(state: DailyState, date: Date = new Date()): boolean {
  const today = tashkentIso(date);
  return Boolean(state.last_published[today]) && process.env.FORCE !== "1";
}

export function markPublishedToday(state: DailyState, marker: string = new Date().toISOString(), date: Date = new Date()): void {
  state.last_published[tashkentIso(date)] = marker;
}
