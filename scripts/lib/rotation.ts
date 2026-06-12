/**
 * Rotation helper for weekly rubrics that pick the longest-not-used entry
 * from a curated pool (`old`, `lifehack`, `citizens-voice`, `city-guide`).
 *
 * Each rubric stores its rotation state in a small JSON file:
 *   { used: { <entry_id>: <ISO timestamp>, ... } }
 *
 * Usage:
 *   const entries = loadEntries<Hack>(`tashkent-lifehacks.json`, "entries");
 *   const state = loadRotationState("tashkent-lifehack-state.json");
 *   const next = pickNext(entries, state);
 *   ...publish next...
 *   markUsed(state, next.id);
 *   saveRotationState("tashkent-lifehack-state.json", state);
 */

import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { SCRIPTS_DATA } from "./config.ts";

export interface RotationState { used: Record<string, string> }

export function loadRotationState(filename: string): RotationState {
  const path = `${SCRIPTS_DATA}/${filename}`;
  if (!existsSync(path)) return { used: {} };
  try { return JSON.parse(readFileSync(path, "utf8")) as RotationState; }
  catch { return { used: {} }; }
}

export function saveRotationState(filename: string, s: RotationState): void {
  writeFileSync(`${SCRIPTS_DATA}/${filename}`, JSON.stringify(s, null, 2));
}

/**
 * Pick the entry that hasn't been used the longest. Unused entries come first
 * (sorted by id for stable order); then used ones in order of last-used ascending.
 */
export function pickNext<T extends { id: string }>(entries: T[], state: RotationState): T {
  if (entries.length === 0) throw new Error("pickNext: no entries");
  const scored = entries.map((e) => ({
    e,
    last: state.used[e.id] ? new Date(state.used[e.id]).getTime() : 0,
  }));
  scored.sort((a, b) => a.last - b.last || a.e.id.localeCompare(b.e.id));
  return scored[0].e;
}

export function markUsed(state: RotationState, id: string, ts: string = new Date().toISOString()): void {
  state.used[id] = ts;
}

/**
 * Returns the fraction of the pool that's been used in the last cycle. When
 * this gets close to 1, the operator should be alerted to grow the pool.
 */
export function rotationCoverage<T extends { id: string }>(entries: T[], state: RotationState): number {
  if (entries.length === 0) return 1;
  const used = entries.filter((e) => state.used[e.id]).length;
  return used / entries.length;
}
