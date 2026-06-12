/**
 * Cost-log helper — append-only JSONL of every LLM/image call across all
 * Tashkent rubric scripts. Lets us answer «сколько потрачено за неделю»
 * + spot anomalies (rubric blew up in cost).
 *
 * Each line is one API call:
 *   { ts, caller, provider, model, input_tokens?, output_tokens?, cost_usd }
 *
 * Best-effort: append failures are logged but never block the publish.
 */
import { appendFileSync } from "node:fs";
import { SCRIPTS_DATA } from "./config.ts";

const COST_LOG_PATH = `${SCRIPTS_DATA}/cost.jsonl`;

export interface CostEntry {
  ts: string;
  caller: string;
  provider: "openrouter" | "gemini" | string;
  model: string;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd: number;
}

/** Derive caller name from the current entrypoint script — no per-script wiring needed. */
export function callerName(): string {
  const p = process.argv[1] ?? "";
  const m = p.match(/tashkent-([\w-]+)\.ts$/);
  return m ? m[1] : (p.split("/").pop() ?? "unknown");
}

export function appendCost(entry: CostEntry): void {
  try {
    appendFileSync(COST_LOG_PATH, JSON.stringify(entry) + "\n");
  } catch (err) {
    console.error("appendCost failed:", err instanceof Error ? err.message : err);
  }
}

/**
 * Approximate cost calculator for Claude Haiku 4.5 via OpenRouter.
 * As of 2026-05: $1.00 / Mtok input, $5.00 / Mtok output (passthrough pricing).
 * Tune here as pricing changes.
 */
export function haikuCostUsd(inputTokens: number, outputTokens: number): number {
  return (inputTokens / 1_000_000) * 1.00 + (outputTokens / 1_000_000) * 5.00;
}

/** Fixed-cost approximation for Gemini 2.5 Flash Image per generated image. */
export const GEMINI_FLASH_IMAGE_COST_USD = 0.039;
