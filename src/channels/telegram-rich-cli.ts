/**
 * CLI wrapper around the Rich Message engine, so non-nanoclaw callers (the
 * senior Claude Code session's hook + skill) can send a Rich Message without
 * importing the module graph. Reuses the same `sendRichOrFallback` engine —
 * single source of truth.
 *
 * Usage:
 *   node dist/channels/telegram-rich-cli.js --chat-id <id> [--reply-to <mid>] \
 *        [--thread-id <tid>] [--silent] [--token-file <path>] [--file <md>]
 *
 * Markdown body is read from --file, else from stdin.
 * Token resolution: --token-file → $TELEGRAM_BOT_TOKEN →
 *   ~/.claude/channels/telegram/.env  (TELEGRAM_BOT_TOKEN=...)
 *
 * Prints a one-line JSON result: {"ok":true,"via":"rich","messageId":942}
 * Exit code 0 on delivery (any tier), 1 on total failure / bad args.
 */

import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { sendRichOrFallback, type RichSendOpts } from './telegram-rich.js';

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : undefined;
}
function flag(name: string): boolean {
  return process.argv.includes(`--${name}`);
}

function resolveToken(): string | undefined {
  const tokenFile = arg('token-file') ?? `${homedir()}/.claude/channels/telegram/.env`;
  if (process.env.TELEGRAM_BOT_TOKEN) return process.env.TELEGRAM_BOT_TOKEN;
  try {
    const env = readFileSync(tokenFile, 'utf8');
    return (env.match(/^TELEGRAM_BOT_TOKEN=(.+)$/m) || [])[1]?.trim();
  } catch {
    return undefined;
  }
}

async function readStdin(): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const c of process.stdin) chunks.push(c as Buffer);
  return Buffer.concat(chunks).toString('utf8');
}

async function main(): Promise<number> {
  const chatId = arg('chat-id');
  if (!chatId) {
    console.error('error: --chat-id is required');
    return 1;
  }
  const token = resolveToken();
  if (!token) {
    console.error('error: no bot token (set --token-file, $TELEGRAM_BOT_TOKEN, or ~/.claude/channels/telegram/.env)');
    return 1;
  }

  const file = arg('file');
  const markdown = file ? readFileSync(file, 'utf8') : await readStdin();
  if (!markdown.trim()) {
    console.error('error: empty message body');
    return 1;
  }

  const opts: RichSendOpts = {};
  const replyTo = arg('reply-to');
  if (replyTo) opts.replyToMessageId = Number(replyTo);
  const threadId = arg('thread-id');
  if (threadId) opts.messageThreadId = Number(threadId);
  if (flag('silent')) opts.disableNotification = true;

  const result = await sendRichOrFallback(token, chatId, markdown, opts);
  console.log(JSON.stringify(result));
  return result.ok ? 0 : 1;
}

main().then((code) => process.exit(code));
