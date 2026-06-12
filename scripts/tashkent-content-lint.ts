/**
 * tashkent-content-lint
 * ─────────────────────
 * Static QA scanner for Uzbek (Latin) text inside the Tashkent curated-data
 * JSON files (`scripts/data/tashkent-*.json`). Catches three classes of bugs
 * that have been observed reaching production:
 *
 *   1. CYRILLIC contamination     — any [А-Яа-яЁё] inside a *_uz / uz field
 *                                   (including the easy-to-miss confusables
 *                                   и/к/е/о/а/р/с/х/у/В/Н/М/Т that look
 *                                   identical to Latin)              → ERROR
 *   2. RUSSIANISM                 — Russian roots inflected with Uzbek endings
 *                                   (poezdkani, skidka, zakaz qilish, …)
 *                                                                    → WARN
 *   3. KNOWN-BAD / INVENTED WORDS — "asman" (should be "osmon"),
 *                                   "nuro'rida" (nonsense), "balanroq"
 *                                   (non-standard), etc.             → WARN
 *
 * The walker is generic: it recursively walks every loaded JSON, and on a
 * string-valued key named `uz` or ending in `_uz` (e.g. `title_uz`,
 * `name_uz`, `topic_uz`, `address_uz`, `hours_uz`, `category_uz`,
 * `answer_uz`, `body_uz`, …) it runs all checks. So new shapes are picked
 * up automatically without code changes.
 *
 * USAGE
 *   bun run scripts/tashkent-content-lint.ts             # human-readable report
 *   bun run scripts/tashkent-content-lint.ts --json      # machine report on stdout
 *   bun run scripts/tashkent-content-lint.ts --alert     # also DM the SMM group on errors
 *
 * EXIT CODE
 *   0 — no hard errors (warnings OK)
 *   1 — at least one Cyrillic finding
 *   2 — usage / IO error
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { SCRIPTS_DATA, readBotToken } from "./lib/config.ts";
import { notifyAlerts } from "./lib/publish.ts";

// ─── Rule set ──────────────────────────────────────────────────────────────

/** Hard error: any Cyrillic letter (incl. the visual look-alikes). */
const CYRILLIC = /[А-Яа-яЁё]/g;

/**
 * Russianism patterns — Russian roots that slip in with Uzbek endings.
 * Matched word-boundary insensitive to Uzbek apostrophes (so "skidkasi"
 * triggers as well as "skidka").
 *
 * Each entry: { re, fix, label } — `fix` is the suggested Uzbek alternative
 * shown to the operator; `label` is what shows in the report.
 */
interface Russianism { re: RegExp; fix: string; label: string }
const RUSSIANISMS: Russianism[] = [
  { re: /\bpoezdk\w*\b/iu,        fix: "sayohat / safar",         label: "poezdka" },
  { re: /\bskidk\w*\b/iu,         fix: "chegirma",                label: "skidka" },
  { re: /\bzakaz\w*\b/iu,         fix: "buyurtma",                label: "zakaz" },
  { re: /\bremont\w*\b/iu,        fix: "ta'mir / ta'mirlash",     label: "remont" },
  { re: /\binstrukciya\w*\b/iu,   fix: "yo'riqnoma / qo'llanma",  label: "instrukciya" },
  { re: /\bpodpisk\w*\b/iu,       fix: "obuna",                   label: "podpiska" },
  { re: /\bspravk\w*\b/iu,        fix: "ma'lumotnoma",            label: "spravka" },
  { re: /\bobyavleni\w*\b/iu,     fix: "e'lon",                   label: "obyavleniye" },
  { re: /\bkomandirovk\w*\b/iu,   fix: "xizmat safari",           label: "komandirovka" },
  { re: /\bobshyezhiti\w*\b/iu,   fix: "yotoqxona",               label: "obshyezhitiye" },
  { re: /\bobshchezhiti\w*\b/iu,  fix: "yotoqxona",               label: "obshchezhitiye" },
  { re: /\bnachalnik\w*\b/iu,     fix: "boshliq / rahbar",        label: "nachalnik" },
  { re: /\bpodarok\w*\b/iu,       fix: "sovg'a",                  label: "podarok" },
  { re: /\bprazdnik\w*\b/iu,      fix: "bayram",                  label: "prazdnik" },
  { re: /\bspisok\w*\b/iu,        fix: "ro'yxat",                 label: "spisok" },
  { re: /\bholodilnik\w*\b/iu,    fix: "muzlatgich",              label: "holodilnik" },
  { re: /\bstiralk\w*\b/iu,       fix: "kir yuvish mashinasi",    label: "stiralka" },
  { re: /\boficialn\w*\b/iu,      fix: "rasmiy",                  label: "oficialniy" },
];

/**
 * Known-bad: invented words, nonsense forms, and specific wrong-word picks
 * the LLM keeps emitting. These are warnings (not errors) so an operator
 * can still ship if the lint runs against a one-off that actually meant it.
 */
interface BadWord { re: RegExp; fix: string; label: string }
const KNOWN_BAD: BadWord[] = [
  { re: /\basman\w*\b/iu,         fix: "osmon (sky)",          label: "asman" },
  { re: /\bnuro'rid\w*\b/iu,      fix: "davomida",             label: "nuro'rida" },
  { re: /\byondek\s+put\w*\b/iu,  fix: "yon-atrofda",          label: "yondek puta" },
  { re: /\bxunlik\b/iu,           fix: "kunlik / kun davomidagi", label: "xunlik" },
  { re: /\bbalanroq\b/iu,         fix: "yuqoriroq / balandroq", label: "balanroq" },
  { re: /\bqish\s+ko'rinishida\b/iu, fix: "qish manzarasida",  label: "qish ko'rinishida (calque)" },
];

// ─── Findings shape ────────────────────────────────────────────────────────

export type Severity = "error" | "warn";

export interface Finding {
  file: string;          // basename only
  path: string;          // JSONPath-ish: "entries[3].title_uz" or "03-21.uz"
  field: string;         // the offending key ("uz", "title_uz", …)
  severity: Severity;
  rule: string;          // "cyrillic" | "russianism:skidka" | "bad-word:asman"
  tokens: string[];      // the actual offending substrings found
  suggestion?: string;   // suggested fix label (only for warns)
  excerpt: string;       // first 120 chars of the value, for context
}

// ─── JSON walker ───────────────────────────────────────────────────────────

/** Returns true if a key holds Uzbek text (`uz`, `title_uz`, `body_uz`, …). */
function isUzField(key: string): boolean {
  return key === "uz" || key.endsWith("_uz");
}

/** Walk a parsed JSON tree, yielding every (path, field, value) for uz fields. */
function* walkUz(node: unknown, prefix = ""): Generator<{ path: string; field: string; value: string }> {
  if (Array.isArray(node)) {
    for (let i = 0; i < node.length; i++) {
      yield* walkUz(node[i], `${prefix}[${i}]`);
    }
    return;
  }
  if (node && typeof node === "object") {
    // Try to use an `id` or a date-like top-level key as the path hint where
    // available — purely cosmetic, doesn't affect correctness.
    const obj = node as Record<string, unknown>;
    const idHint = typeof obj.id === "string" ? `(id=${obj.id})` : "";
    for (const [k, v] of Object.entries(obj)) {
      if (k.startsWith("_")) continue; // skip _comment etc.
      const next = prefix ? `${prefix}.${k}` : k;
      if (typeof v === "string" && isUzField(k)) {
        yield { path: `${next}${idHint}`, field: k, value: v };
      } else if (v && typeof v === "object") {
        yield* walkUz(v, next);
      }
    }
  }
}

// ─── Checks ────────────────────────────────────────────────────────────────

function excerpt(s: string, max = 120): string {
  const one = s.replace(/\s+/g, " ").trim();
  return one.length <= max ? one : one.slice(0, max - 1) + "…";
}

function dedupe(arr: string[]): string[] {
  return [...new Set(arr)];
}

function checkValue(file: string, path: string, field: string, value: string): Finding[] {
  const out: Finding[] = [];

  // 1. Cyrillic
  const cyr = value.match(CYRILLIC);
  if (cyr && cyr.length > 0) {
    out.push({
      file, path, field,
      severity: "error",
      rule: "cyrillic",
      tokens: dedupe(cyr),
      excerpt: excerpt(value),
    });
  }

  // 2. Russianisms
  for (const r of RUSSIANISMS) {
    const m = value.match(new RegExp(r.re.source, r.re.flags.includes("g") ? r.re.flags : r.re.flags + "g"));
    if (m && m.length > 0) {
      out.push({
        file, path, field,
        severity: "warn",
        rule: `russianism:${r.label}`,
        tokens: dedupe(m),
        suggestion: r.fix,
        excerpt: excerpt(value),
      });
    }
  }

  // 3. Known-bad
  for (const r of KNOWN_BAD) {
    const m = value.match(new RegExp(r.re.source, r.re.flags.includes("g") ? r.re.flags : r.re.flags + "g"));
    if (m && m.length > 0) {
      out.push({
        file, path, field,
        severity: "warn",
        rule: `bad-word:${r.label}`,
        tokens: dedupe(m),
        suggestion: r.fix,
        excerpt: excerpt(value),
      });
    }
  }

  return out;
}

// ─── Scan ──────────────────────────────────────────────────────────────────

function listDataFiles(): string[] {
  return readdirSync(SCRIPTS_DATA)
    .filter((f) => f.startsWith("tashkent-") && f.endsWith(".json"))
    // skip holiday-special — owned by a separate operator/agent
    .filter((f) => !f.startsWith("tashkent-holiday-special"))
    // skip pure state/log files where no human-authored UZ content lives
    .filter((f) => !f.endsWith("-state.json") && !f.startsWith("tashkent-discussion-welcome-pinned") && !f.startsWith("tashkent-welcome-pinned"))
    .map((f) => join(SCRIPTS_DATA, f))
    .filter((p) => statSync(p).isFile());
}

function scanAll(): Finding[] {
  const findings: Finding[] = [];
  for (const file of listDataFiles()) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(readFileSync(file, "utf8"));
    } catch (e) {
      findings.push({
        file: basename(file), path: "(root)", field: "(file)",
        severity: "error", rule: "parse-error",
        tokens: [e instanceof Error ? e.message : String(e)],
        excerpt: "",
      });
      continue;
    }
    for (const { path, field, value } of walkUz(parsed)) {
      for (const f of checkValue(basename(file), path, field, value)) {
        findings.push(f);
      }
    }
  }
  return findings;
}

function basename(p: string): string {
  const i = p.lastIndexOf("/");
  return i < 0 ? p : p.slice(i + 1);
}

// ─── Reporting ─────────────────────────────────────────────────────────────

function renderHuman(findings: Finding[]): string {
  if (findings.length === 0) return "tashkent-content-lint: 0 findings. UZ content is clean.\n";

  const errors = findings.filter((f) => f.severity === "error");
  const warns  = findings.filter((f) => f.severity === "warn");

  const lines: string[] = [];
  lines.push(`tashkent-content-lint: ${errors.length} error(s), ${warns.length} warning(s).\n`);

  // Group by file for readability
  const byFile = new Map<string, Finding[]>();
  for (const f of findings) {
    if (!byFile.has(f.file)) byFile.set(f.file, []);
    byFile.get(f.file)!.push(f);
  }
  for (const [file, fs] of byFile) {
    lines.push(`── ${file} (${fs.filter((x) => x.severity === "error").length} error / ${fs.filter((x) => x.severity === "warn").length} warn)`);
    for (const f of fs) {
      const sev = f.severity === "error" ? "ERROR" : "warn ";
      const sug = f.suggestion ? `  → suggest: ${f.suggestion}` : "";
      lines.push(`  [${sev}] ${f.rule}  at ${f.path}.${f.field}`);
      lines.push(`         tokens: ${f.tokens.map((t) => JSON.stringify(t)).join(", ")}${sug}`);
      if (f.excerpt) lines.push(`         excerpt: ${f.excerpt}`);
    }
    lines.push("");
  }
  return lines.join("\n");
}

function renderTelegramSummary(findings: Finding[]): string {
  const errors = findings.filter((f) => f.severity === "error");
  const warns  = findings.filter((f) => f.severity === "warn");
  const byFile = new Map<string, { e: number; w: number }>();
  for (const f of findings) {
    const cur = byFile.get(f.file) ?? { e: 0, w: 0 };
    if (f.severity === "error") cur.e++; else cur.w++;
    byFile.set(f.file, cur);
  }
  const lines = [
    `🧹 tashkent-content-lint (weekly)`,
    `${errors.length} error · ${warns.length} warn across ${byFile.size} file(s).`,
    "",
  ];
  for (const [file, c] of byFile) {
    lines.push(`• ${file}: ${c.e}e / ${c.w}w`);
  }
  if (errors.length > 0) {
    lines.push("");
    lines.push("Top errors:");
    for (const f of errors.slice(0, 5)) {
      lines.push(`  - ${f.file} ${f.path}.${f.field}: ${f.rule} (${f.tokens.slice(0, 3).join(",")})`);
    }
  }
  return lines.join("\n");
}

// ─── CLI ───────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  const args = new Set(process.argv.slice(2));
  const wantJson  = args.has("--json");
  const wantAlert = args.has("--alert");

  const findings = scanAll();
  const hardErrors = findings.filter((f) => f.severity === "error").length;

  if (wantJson) {
    process.stdout.write(JSON.stringify({
      generated_at: new Date().toISOString(),
      data_dir: SCRIPTS_DATA,
      counts: {
        errors: hardErrors,
        warnings: findings.length - hardErrors,
        total: findings.length,
      },
      findings,
    }, null, 2) + "\n");
  } else {
    process.stdout.write(renderHuman(findings));
  }

  if (wantAlert && hardErrors > 0) {
    try {
      const token = readBotToken();
      await notifyAlerts(token, renderTelegramSummary(findings));
    } catch (e) {
      console.error(`notifyAlerts failed: ${e instanceof Error ? e.message : e}`);
    }
  }

  process.exit(hardErrors > 0 ? 1 : 0);
}

main().catch((e) => {
  console.error("tashkent-content-lint fatal:", e);
  process.exit(2);
});
