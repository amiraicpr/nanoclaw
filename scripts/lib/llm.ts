/**
 * Wrapper for OpenRouter LLM calls used across rubric scripts.
 *
 * - `callHaikuJson` — JSON-mode call to Claude Haiku 4.5 with code-fence
 *   cleanup, parse error reporting, and configurable max_tokens.
 * - `polishUzbek` — second-pass Uzbek (Latin) cleanup for an arbitrary
 *   set of fields. Rejects responses with Cyrillic letters.
 */

import type { Lang } from "./channels.ts";
import { appendCost, callerName, haikuCostUsd } from "./cost-log.ts";

export const HAIKU = "anthropic/claude-haiku-4.5";

interface CallOpts {
  model?: string;
  maxTokens?: number;
  jsonMode?: boolean;
}

/**
 * Call OpenRouter chat completions with sensible defaults. Returns the
 * cleaned-up text content (`}`-fence stripped) or null on transport/parse
 * failure. JSON-mode is on by default — pass `jsonMode: false` for free text.
 */
export async function callLlm(prompt: string, key: string, opts: CallOpts = {}): Promise<string | null> {
  const body = {
    model: opts.model ?? HAIKU,
    max_tokens: opts.maxTokens ?? 1600,
    messages: [{ role: "user", content: prompt }],
    ...(opts.jsonMode !== false ? { response_format: { type: "json_object" } } : {}),
  };
  const res = await fetch("https://openrouter.ai/api/v1/chat/completions", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    console.error(`LLM HTTP ${res.status} ${res.statusText}`);
    return null;
  }
  const json = await res.json();
  // Log cost — best-effort, doesn't block.
  try {
    const usage = json.usage ?? {};
    const inT = usage.prompt_tokens ?? 0;
    const outT = usage.completion_tokens ?? 0;
    appendCost({
      ts: new Date().toISOString(),
      caller: callerName(),
      provider: "openrouter",
      model: body.model,
      input_tokens: inT,
      output_tokens: outT,
      cost_usd: typeof usage.cost === "number" ? usage.cost : haikuCostUsd(inT, outT),
    });
  } catch { /* ignore — cost-log is best-effort */ }
  let text = (json.choices?.[0]?.message?.content ?? "").trim();
  // Strip code fences if model emitted them despite response_format.
  text = text.replace(/^`+\s*(?:json)?\s*\n?/i, "").replace(/\n?`+\s*$/g, "").trim();
  // Pull out the JSON object if wrapped in prose (chat-style models sometimes
  // emit `{...}\n\n**Notes:** ...` even under response_format=json_object).
  // We slice from the first `{` to the LAST `}` whenever both exist — even
  // when the `{` is at position 0, because the model may append commentary.
  const firstBrace = text.indexOf("{");
  const lastBrace  = text.lastIndexOf("}");
  if (firstBrace !== -1 && lastBrace !== -1 && lastBrace > firstBrace) {
    text = text.slice(firstBrace, lastBrace + 1);
  }
  return text;
}

/** Convenience: call + JSON.parse + shape-check. Returns null on any failure. */
export async function callHaikuJson<T>(
  prompt: string,
  key: string,
  validate: (parsed: unknown) => parsed is T,
  opts: CallOpts = {},
): Promise<T | null> {
  const text = await callLlm(prompt, key, opts);
  if (!text) return null;
  try {
    const parsed = JSON.parse(text);
    if (validate(parsed)) return parsed;
    console.error(`callHaikuJson: shape validation failed. First 200 chars: ${text.slice(0, 200)}`);
    return null;
  } catch (e) {
    console.error(`callHaikuJson: parse error: ${e instanceof Error ? e.message : e}`);
    console.error(`First 300 chars: ${text.slice(0, 300)}`);
    return null;
  }
}

/**
 * Second-pass Uzbek polish — strengthened with an in-prompt mini-corpus of
 * common Haiku-failure pairs (invented words, Russianisms, stray Cyrillic
 * letters in otherwise-Latin words). The prompt now:
 *   - explicitly forbids word-for-word translation from the Russian reference
 *   - lists 12 concrete wrong→right examples drawn from observed outputs
 *   - flags any Russianism as a hard failure (not "stylistic")
 *   - rejects stray Cyrillic confusables (и / к / е / о / а / р / с / х)
 *   - keeps the post-call Cyrillic guard for defence-in-depth
 *
 * Signature is unchanged — every rubric script calls this exactly the same way.
 * Takes a record of field-name → draft Uzbek text alongside the equivalent
 * Russian fields (used as semantic reference, not a template). Returns the
 * polished record, or the original draft if the polish call failed or
 * introduced Cyrillic letters.
 */
export async function polishUzbek<F extends string>(
  uz: Record<F, string>,
  ru: Record<F, string>,
  key: string,
): Promise<Record<F, string>> {
  const fields = Object.keys(uz) as F[];
  const ruDump = fields.map((f) => `  ${f}: ${ru[f]}`).join("\n");
  const uzDump = fields.map((f) => `  ${f}: ${uz[f]}`).join("\n");

  const prompt = `You are a senior Uzbek (Latin script) editor working on a daily Tashkent news channel. The draft below was machine-translated and contains TYPICAL bugs you must fix. Your job is to rewrite each field as natural, literary Uzbek — NOT to translate the Russian word-for-word.

================ HARD RULES ================
1. Latin script ONLY. Any Cyrillic letter is a hard failure. This includes "confusable" Cyrillic letters that look identical to Latin: и к е о а р с х у В Н М Т (these often slip in mid-word, e.g. "fotogeniк" with Cyrillic к, "akvariumи" with Cyrillic и). Every single character must be Latin.
2. NO Russianisms. Russian roots inflected with Uzbek endings are a hard failure, not a stylistic choice. See the wrong→right corpus below.
3. NO invented words. If unsure, use the simpler standard term.
4. DO NOT translate the Russian word-by-word. READ the Russian for meaning, then WRITE in Uzbek as a native editor would. The Russian is reference, not a template.
5. Keep tone warm and journalistic-light. Same approximate length as the Russian.

================ COMMON BUGS — wrong → right ================
These are real failure patterns. Hunt for them and fix them.

  WORD INVENTION / WRONG-WORD:
    bulutli asman           → bulutli osmon              (sky = osmon, "asman" is NOT a word)
    kun nuro'rida           → kun davomida                ("nuro'rida" is nonsense)
    yondek puta             → yon-atrofda / yaqin atrofda ("puta" is not Uzbek)
    xunlik                  → kunlik / kun davomidagi     ("xunlik" is invented)
    narx balanroq           → narx yuqoriroq              ("balanroq" not standard)
    qish ko'rinishida       → qish manzarasida            (kalque)
    deyarli har bir         → deyarli barcha              (sometimes the right Uzbek idiom)

  RUSSIANISMS (Russian root + Uzbek ending — always fix):
    poezdka / poezdkani     → sayohat / sayohatni
    skidka / skidkalar      → chegirma / chegirmalar
    zakaz qilish            → buyurtma berish
    zakazchi                → buyurtmachi
    remont / remontlash     → ta'mir / ta'mirlash
    instrukciya             → yo'riqnoma / qo'llanma
    podpiska                → obuna
    spravka                 → ma'lumotnoma
    sayt                    → (keep "sayt" — it's standard) but: oficialniy sayt → rasmiy sayt
    obyavleniye             → e'lon
    komandirovka            → xizmat safari
    obshyezhitiye           → yotoqxona
    nachalnik               → boshliq / rahbar
    podarok                 → sovg'a
    prazdnik                → bayram
    spisok                  → ro'yxat
    sumka                   → sumka (OK in modern UZ, but: ryukzak → ryukzak/orqa sumka)
    holodilnik              → muzlatgich
    stiralka                → kir yuvish mashinasi
    televizor               → televizor (OK)
    kompyuter               → kompyuter (OK)

  STRAY CYRILLIC inside Latin words (most common; scan character-by-character):
    fotogeniк (Cyrillic к)  → fotogenik
    akvариumi (mixed)       → akvariumi
    Тoshkent (Cyrillic Т)   → Toshkent
    мetro (Cyrillic м)      → metro
    кun (Cyrillic к)        → kun
    sарyon (Cyrillic а р)   → saryon (and check the word is even real)

================ INPUT ================

Russian (semantic reference — DO NOT mirror its word order or vocabulary):
${ruDump}

Uzbek (draft to fix — contains some of the bugs above):
${uzDump}

================ OUTPUT ================
Return JSON only with the same keys. Every value must be 100% Latin script, free of Russianisms, and read naturally to a native Tashkent reader.
{${fields.map((f) => `"${f}":"..."`).join(",")}}`;

  const polished = await callHaikuJson<Record<string, string>>(
    prompt,
    key,
    (p): p is Record<string, string> =>
      !!p && typeof p === "object" && fields.every((f) => typeof (p as Record<string, unknown>)[f] === "string"),
    { maxTokens: 1600 },
  );
  if (!polished) return uz;

  // Hard-reject if Cyrillic snuck through any field — keep original draft.
  const cyrillic = /[А-Яа-яЁё]/;
  for (const f of fields) {
    if (cyrillic.test(polished[f])) {
      console.error(`polishUzbek: Cyrillic in ${f}, keeping draft`);
      return uz;
    }
  }
  return polished as Record<F, string>;
}
