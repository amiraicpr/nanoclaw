#!/usr/bin/env -S /Users/amirai/.bun/bin/bun
/**
 * PreToolUse hook for `mcp__plugin_telegram_telegram__reply`.
 *
 * Intercepts the tool call, checks the `text` field for unescaped Markdown
 * markers, and — when found — pipes the text through nanoclaw's
 * `markdownToTelegramV2` converter and sets `format: "markdownv2"` on the
 * call. This prevents the recurring failure mode where Claude writes a
 * markdown-shaped reply (with **bold**, lists, code, tables) but forgets
 * to convert it before sending, and Telegram renders it as literal
 * `**word**` / `\|---\|`.
 *
 * Pass-through cases (returns empty JSON, no mutation):
 *   - tool is not the Telegram reply tool
 *   - format is already "markdownv2" (assume caller already converted)
 *   - text has no markdown markers at all (plain text is fine raw)
 *   - converter import fails (avoid blocking on infra issues)
 *
 * Mutates by emitting `{"hookSpecificOutput":{...,"modifiedInput":{...}}}`
 * on stdout. Only includes the mutated fields — Claude Code merges them
 * with the original input.
 */

const CONVERTER_PATH = "/Users/amirai/nanoclaw/dist/channels/telegram-markdown-v2.js";

interface HookInput {
  hook_event_name?: string;
  tool_name?: string;
  tool_input?: Record<string, unknown>;
}

function passThrough(): never {
  process.stdout.write("{}");
  process.exit(0);
}

let input: HookInput;
try {
  input = await Bun.stdin.json() as HookInput;
} catch {
  // No JSON on stdin — nothing to do.
  passThrough();
}

if (input.tool_name !== "mcp__plugin_telegram_telegram__reply") passThrough();

const toolInput = input.tool_input ?? {};
const text = (toolInput.text as string) ?? "";
const currentFormat = (toolInput.format as string | undefined);

if (currentFormat === "markdownv2") passThrough(); // already converted

// Markdown markers we look for. Conservative — only triggers on patterns
// that would actually render poorly as raw text.
const hasMarkdown =
  /\*\*[^*\s]/.test(text) ||              // **bold**
  /__[^_\s]/.test(text) ||                // __italic__
  /(?:^|\n)\s*[-*•]\s+\S/.test(text) ||   // bulleted list
  /(?:^|\n)\s*\d+\.\s+\S/.test(text) ||   // numbered list
  /(?:^|\n)#+\s+\S/.test(text) ||         // # headings
  /`[^`\n]+`/.test(text) ||               // `code`
  /\[[^\]]+\]\([^)]+\)/.test(text) ||     // [link](url)
  /\|[^\n]*\|/.test(text);                // | table | (we want to nuke these → user agreed)

if (!hasMarkdown) passThrough();

let converted: string;
try {
  const mod = await import(CONVERTER_PATH);
  if (typeof mod.markdownToTelegramV2 !== "function") passThrough();
  converted = mod.markdownToTelegramV2(text);
} catch (err) {
  // If converter import fails, don't block — let the call proceed unmodified.
  console.error(`[mv2-hook] import failed: ${err instanceof Error ? err.message : err}`);
  passThrough();
}

// Claude Code's PreToolUse hook API does NOT support mutating tool inputs.
// (Verified May 2026 — earlier guidance suggesting `modifiedInput` was wrong.)
// So the hook BLOCKS the call with a precise reason that contains the
// already-converted text — Claude reads the reason, copy-pastes the
// converted text into a new call with format=markdownv2.
const reason = `Telegram MV2 hook intercepted raw markdown. The tool call would render literal '**bold**' etc. in chat. Use the converted text below in your next call (set format: "markdownv2"):

================ CONVERTED TEXT — copy verbatim ================
${converted}
================================================================

Or run the converter manually for future calls:
  cat << 'BODY' | /Users/amirai/.bun/bin/bun -e 'const {markdownToTelegramV2} = await import("${CONVERTER_PATH}"); process.stdout.write(markdownToTelegramV2(await Bun.stdin.text()));'
  <your markdown>
  BODY`;

process.stdout.write(JSON.stringify({
  hookSpecificOutput: {
    hookEventName: "PreToolUse",
    permissionDecision: "deny",
    permissionDecisionReason: reason,
  },
}));
process.exit(0);
