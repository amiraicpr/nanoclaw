/**
 * Pool expander — given a content-rotation JSON file and a target count, asks
 * Haiku to generate N new entries that match the schema of existing entries.
 * Output is printed as a JSON array snippet ready to append to the `entries`
 * array of the original file (manually, after review).
 *
 * Usage:
 *   bun run scripts/tashkent-grow-pool.ts <file> <count>
 *
 * Examples:
 *   bun run scripts/tashkent-grow-pool.ts tashkent-lifehacks.json 13
 *   bun run scripts/tashkent-grow-pool.ts tashkent-old-places.json 12
 *   bun run scripts/tashkent-grow-pool.ts tashkent-city-guide.json 9
 *
 * The tool intentionally does NOT auto-append — content trust matters.
 * Review the output, vet each entry against your real knowledge of
 * Tashkent, then paste into the file.
 */

import { readFileSync } from "node:fs";
import { SCRIPTS_DATA, readOpenRouterKey } from "./lib/config.ts";
import { callHaikuJson } from "./lib/llm.ts";

const FILE_PROMPTS: Record<string, string> = {
  "tashkent-lifehacks.json": `Each lifehack must be a real, currently-true, verifiable practical tip for life in Tashkent — something a resident would actually share with a friend. SECULAR. JOY-first. NO religious tips. NO financial-scam adjacent tricks. Categories: finance, transport, food, civic, utilities, culture, lifestyle.

Tips should:
- Reference real apps, services, businesses operating in Tashkent today (Click, Payme, Korzinka, Yandex Go, Mahalla.uz, etc.)
- Save money, time, or hassle
- Be timeless OR current at time of writing
- NEVER cite specific phone numbers / addresses that you cannot verify

If you can't think of a verifiable tip, write fewer entries rather than fabricate.`,

  "tashkent-old-places.json": `Each entry is a 2-4 sentence verifiable historical vignette about a specific Tashkent building, neighborhood, person, or moment. SECULAR — describe architecture/people/events, NOT religious doctrine. Cover Soviet-era + post-independence built fabric + cultural figures. Examples already in the file: Broadway, Hotel Uzbekistan, Kosmonavtlar metro, Alay Bazaar, Navoi Park, TV Tower, Courage Monument, Navoi Theatre.

Each entry must reference a REAL named place/person you can verify exists. If unsure, write fewer rather than fabricate. Suggested topics: Pakhtakor Stadium, Mukimi Theatre, State Conservatory, Druzhba Narodov Palace, Bunyodkor Stadium, Magic Bridge, Tashkent Independence Square evolution, Lokomotiv Park, Tashkent Botanical Garden, Tashkentland (later Magic City), Druzhba metro station, Khalqlar Dustligi metro etc.`,

  "tashkent-city-guide.json": `Each entry is a real place worth visiting in Tashkent right now — café, restaurant, park, museum, gallery, shop, viewpoint. SECULAR. Include category + REAL verified address + general hours + a 2-4 sentence description that gives a sense of the place.

Suggested categories: park, dining, museum, viewpoint, cultural, shopping, sports. Already in the file: Magic City Park, Minor Café District, National Park, State Museum of Arts, Plov Centre on Darveshboshi, House of Photography. Add new VERIFIABLE places — chains and well-known museums are easier to verify than small cafés.

If you can't confirm an address/hours, omit the entry rather than guess.`,
};

async function main(): Promise<void> {
  const [filename, countStr] = process.argv.slice(2);
  if (!filename || !countStr) {
    console.error("Usage: bun run scripts/tashkent-grow-pool.ts <filename> <count>");
    process.exit(1);
  }
  const count = parseInt(countStr, 10);
  if (!Number.isInteger(count) || count < 1 || count > 30) {
    console.error("count must be 1-30");
    process.exit(1);
  }
  const guidance = FILE_PROMPTS[filename];
  if (!guidance) {
    console.error(`No prompt template for ${filename}. Add one to FILE_PROMPTS in this script.`);
    process.exit(1);
  }

  const orKey = readOpenRouterKey();
  if (!orKey) { console.error("OpenRouter key required"); process.exit(1); }

  const path = `${SCRIPTS_DATA}/${filename}`;
  const existing = JSON.parse(readFileSync(path, "utf8"));
  const sample = (existing.entries ?? []).slice(0, 3);
  const existingIds = new Set<string>((existing.entries ?? []).map((e: { id: string }) => e.id));

  const prompt = `You are extending the content pool for a Tashkent channel rubric. Generate ${count} NEW entries that match the EXACT shape of the sample below.

Editorial line (non-negotiable):
${guidance}

Sample entries (schema reference — keep all the same fields, in the same shape):

${JSON.stringify(sample, null, 2)}

EXISTING IDs to NOT duplicate: ${[...existingIds].join(", ")}

Rules:
- Output EXACTLY ${count} new entries (or fewer if you can't verify ${count}).
- Each entry needs a NEW unique \`id\` (kebab-case, English).
- Each entry needs all the same fields as the sample (same keys, same shape, three languages).
- Uzbek must be Latin script ONLY — no Cyrillic letters. Russian-origin proper names should be transliterated to Latin in the UZ field.
- Russian is the primary draft; UZ and EN are translations/equivalents of it.
- No religious content. No mosques/minarets/доме/намаз. SECULAR.
- No fabricated facts. If unsure about a detail, omit the entry.

Return JSON only:
{ "entries": [ <new entries> ] }`;

  console.error(`Generating ${count} new entries for ${filename}...`);

  const result = await callHaikuJson<{ entries: unknown[] }>(
    prompt, orKey,
    (p): p is { entries: unknown[] } => !!p && typeof p === "object" && Array.isArray((p as { entries: unknown[] }).entries),
    { maxTokens: 8000 },
  );

  if (!result) {
    console.error("Generation failed");
    process.exit(1);
  }

  console.error(`Got ${result.entries.length} entries. Review and append to ${path}'s "entries" array.\n`);
  console.log(JSON.stringify(result.entries, null, 2));
}

main().catch((err) => { console.error("fatal:", err); process.exit(1); });
