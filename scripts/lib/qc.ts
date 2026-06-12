/**
 * Pre-flight QC checks for rubric posts. Returns `{ ok, reasons[] }`.
 * Caller decides whether to skip + alert vs publish anyway.
 *
 * Catches the most common LLM failure modes that should NEVER reach
 * the public channels:
 *   - empty / missing content
 *   - body too short / too long
 *   - Cyrillic letters in the Uzbek-Latin field
 *   - banned-sentinel words (religious imagery in secular brand, etc.)
 */

import type { Lang } from "./channels.ts";

export interface QcResult { ok: boolean; reasons: string[] }

/** Default ban-list — non-secular markers we never want in any language. */
export const DEFAULT_BANNED = /(?:^|\s)(?:мечет\w*|минарет\w*|намаз\w*|купол(?:а|ом|у|ах|ов)?|hijab|niqab|qibla|imom|imam|namaz)(?:\s|$|[,.\-—])/i;

interface PostFields { title?: string; body: string }

/**
 * Generic per-language QC. Pass an object with body (and optional title) per Lang.
 *
 * `uzCyrillicTolerance` is the max FRACTION of Cyrillic letters in the UZ body
 * before we reject. Default 0.005 (0.5%) — catches sentence-level drift while
 * tolerating occasional Russian proper nouns or short embedded quotes (event
 * names, source citations). Set to 0 for strict "pure Latin only" content
 * (e.g. ad-hoc curated entries where every UZ char should be Latin).
 */
export function qcCheck(
  content: Record<Lang, PostFields>,
  opts: { minBody?: number; maxBody?: number; banned?: RegExp; uzCyrillicTolerance?: number } = {},
): QcResult {
  const reasons: string[] = [];
  const minBody = opts.minBody ?? 40;
  const maxBody = opts.maxBody ?? 1500;
  const banned = opts.banned ?? DEFAULT_BANNED;
  const uzTolerance = opts.uzCyrillicTolerance ?? 0.005;

  for (const lang of ["ru", "uz", "en"] as Lang[]) {
    const f = content[lang];
    if (!f) { reasons.push(`${lang}: missing`); continue; }
    if (f.title !== undefined && !f.title.trim()) reasons.push(`${lang}: empty title`);
    if (!f.body?.trim()) { reasons.push(`${lang}: empty body`); continue; }
    if (f.body.length < minBody) reasons.push(`${lang}: body too short (${f.body.length})`);
    if (f.body.length > maxBody) reasons.push(`${lang}: body too long (${f.body.length})`);
    if (banned.test(f.body)) reasons.push(`${lang}: banned word detected`);
  }
  // Uzbek must be predominantly Latin script.
  const uz = content.uz;
  if (uz) {
    const cyrTitle = (uz.title?.match(/[А-Яа-яЁё]/g) ?? []).length;
    const titleLen = uz.title?.length ?? 0;
    if (titleLen > 0 && cyrTitle / titleLen > uzTolerance) {
      reasons.push(`uz: ${cyrTitle} Cyrillic letters in title (${(cyrTitle / titleLen * 100).toFixed(1)}% > ${(uzTolerance * 100).toFixed(1)}% tolerance)`);
    }
    const cyrBody = (uz.body?.match(/[А-Яа-яЁё]/g) ?? []).length;
    const bodyLen = uz.body?.length ?? 0;
    if (bodyLen > 0 && cyrBody / bodyLen > uzTolerance) {
      reasons.push(`uz: ${cyrBody} Cyrillic letters in body (${(cyrBody / bodyLen * 100).toFixed(1)}% > ${(uzTolerance * 100).toFixed(1)}% tolerance)`);
    }
  }
  return { ok: reasons.length === 0, reasons };
}

// ─── Dedup ────────────────────────────────────────────────────────────────

function shingles(text: string, n = 3): Set<string> {
  const words = text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
  const s = new Set<string>();
  for (let i = 0; i <= words.length - n; i++) s.add(words.slice(i, i + n).join(" "));
  return s;
}
function overlap(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0;
  let inter = 0;
  for (const x of a) if (b.has(x)) inter++;
  return inter / Math.min(a.size, b.size);
}

/**
 * Check if `body` is a near-duplicate of any text in `recent`. Returns true if
 * 3-word shingle overlap exceeds `threshold` (default 0.7).
 */
export function isDuplicate(body: string, recent: string[], threshold = 0.7): boolean {
  if (recent.length === 0) return false;
  const a = shingles(body);
  return recent.some((s) => overlap(a, shingles(s)) > threshold);
}
