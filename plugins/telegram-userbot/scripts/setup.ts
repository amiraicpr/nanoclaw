/**
 * Interactive auth for the Telegram userbot channel (MTKruto).
 *
 * Reads TELEGRAM_USERBOT_API_ID, TELEGRAM_USERBOT_API_HASH, TELEGRAM_USERBOT_PHONE
 * from .env. Prompts for the SMS code (and 2FA password if set) via @clack/prompts.
 * Persists the session to ~/.nanoclaw-secrets/telegram-userbot/ — outside the repo
 * and outside any container mount.
 *
 * Run once after the userbot phone number is acquired:
 *   pnpm exec tsx scripts/setup-telegram-userbot.ts
 *
 * After success, the channel adapter (src/channels/telegram-user.ts) will pick up
 * the same session on host start. Re-running this script re-authorizes — useful
 * if Telegram revokes the session.
 */
import { mkdir, chmod, readFile, unlink } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

import * as p from '@clack/prompts';
import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

const SESSION_DIR = join(homedir(), '.nanoclaw-secrets', 'telegram-userbot');
const CODE_FILE = '/tmp/telegram-userbot-code';
const CODE_FILE_TIMEOUT_MS = 15 * 60 * 1000;

/**
 * Read the verification code from {CODE_FILE} when running headless (no TTY,
 * e.g. spawned by a remote operator who relays the code via Telegram). The
 * file should contain the digits and nothing else; it is deleted after read.
 * Falls back to {undefined} if the file doesn't appear in time.
 */
async function pollCodeFile(): Promise<string | undefined> {
  const start = Date.now();
  while (Date.now() - start < CODE_FILE_TIMEOUT_MS) {
    try {
      const raw = await readFile(CODE_FILE, 'utf-8');
      await unlink(CODE_FILE).catch(() => {});
      const code = raw.trim();
      if (code.length >= 4) return code;
    } catch {
      // ENOENT — keep polling
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  return undefined;
}

async function ensureSessionDir(): Promise<void> {
  await mkdir(SESSION_DIR, { recursive: true, mode: 0o700 });
  await chmod(SESSION_DIR, 0o700);
}

async function main(): Promise<void> {
  p.intro('Telegram userbot setup (MTKruto)');

  const env = readEnvFile([
    'TELEGRAM_USERBOT_API_ID',
    'TELEGRAM_USERBOT_API_HASH',
    'TELEGRAM_USERBOT_PHONE',
  ]);

  const apiIdStr = env.TELEGRAM_USERBOT_API_ID;
  const apiHash = env.TELEGRAM_USERBOT_API_HASH;
  const phone = env.TELEGRAM_USERBOT_PHONE;

  if (!apiIdStr || !apiHash || !phone) {
    p.log.error(
      'Missing TELEGRAM_USERBOT_API_ID, TELEGRAM_USERBOT_API_HASH, or TELEGRAM_USERBOT_PHONE in .env',
    );
    p.log.message(
      'Get API_ID/HASH from https://my.telegram.org/apps (log in with the userbot account).',
    );
    process.exit(1);
  }

  const apiId = Number(apiIdStr);
  if (!Number.isFinite(apiId) || apiId <= 0) {
    p.log.error(`TELEGRAM_USERBOT_API_ID is not a positive integer: "${apiIdStr}"`);
    process.exit(1);
  }

  await ensureSessionDir();
  p.log.info(`Session dir: ${SESSION_DIR}`);
  p.log.info(`Phone: ${phone}`);

  const storage = new StorageLocalStorage(SESSION_DIR);
  // WebSocket transport: default TCP transport hangs on macOS when the local
  // network blocks outbound to Telegram DC IPs on raw ports. WSS rides over
  // 443/HTTPS which gets through anywhere TLS does.
  const client = new Client({
    storage,
    apiId,
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });

  p.log.step('Connecting to Telegram and starting auth flow...');

  await client.start({
    phone: () => Promise.resolve(phone),
    code: async () => {
      p.log.info(
        `Telegram is sending a verification code to ${phone}. ` +
          `Paste it here OR drop it into ${CODE_FILE} (file is auto-deleted after read).`,
      );
      // Race: interactive prompt OR file-watcher. Whichever resolves first wins.
      // Headless operators (e.g. the host service) write the code to the file;
      // a human at a TTY just types it.
      const fileWatch = pollCodeFile();
      const interactive = (async () => {
        const code = await p.text({
          message: `Verification code for ${phone}`,
          validate: (v) =>
            v && v.trim().length >= 4 ? undefined : 'Code must be at least 4 digits',
        });
        if (p.isCancel(code)) return undefined;
        return code.trim();
      })();
      const winner = await Promise.race([fileWatch, interactive]);
      if (!winner) {
        p.cancel('No verification code received');
        process.exit(1);
      }
      return winner;
    },
    password: async (hint) => {
      const pass = await p.password({
        message: hint
          ? `2FA password (hint: ${hint})`
          : 'Account has 2FA enabled — enter your password',
      });
      if (p.isCancel(pass)) {
        p.cancel('Aborted by user');
        process.exit(1);
      }
      return pass;
    },
  });

  const me = await client.getMe();
  p.outro(
    `Logged in as @${me.username ?? me.firstName ?? me.id} (id=${me.id}). Session saved.`,
  );

  await client.disconnect();
}

main().catch((err) => {
  console.error('[setup-telegram-userbot] failed:', err);
  process.exit(1);
});
