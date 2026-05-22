/**
 * QR-code auth for the Telegram userbot channel.
 *
 * Headless variant of setup-telegram-userbot.ts. Uses raw MTProto
 * `auth.exportLoginToken` to generate a login QR, renders it to PNG, and
 * polls until the user scans the QR from a Telegram app where the target
 * account is already logged in. The PNG path is written to stdout — the
 * caller is responsible for delivering it (e.g. via the Telegram MCP) to
 * the operator.
 *
 * Does NOT support 2FA-protected accounts (no password callback). Use the
 * SMS variant for those.
 */
import { mkdir, writeFile } from 'node:fs/promises';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';

import QRCode from 'qrcode';
import {
  Client,
  StorageLocalStorage,
  transportProviderWebSocket,
} from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

const SESSION_DIR = join(homedir(), '.nanoclaw-secrets', 'telegram-userbot');
const QR_PATH = join(tmpdir(), 'userbot-qr.png');
const QR_PROGRESS = join(tmpdir(), 'userbot-qr-progress.json');
const POLL_DEADLINE_MS = 10 * 60 * 1000;

function tokenToTgUrl(token: Uint8Array): string {
  // tg://login?token=<base64url>
  const b64 = Buffer.from(token).toString('base64');
  const b64url = b64.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `tg://login?token=${b64url}`;
}

async function writeProgress(state: Record<string, unknown>): Promise<void> {
  await writeFile(QR_PROGRESS, JSON.stringify(state, null, 2));
}

async function main(): Promise<void> {
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  if (!env.TELEGRAM_USERBOT_API_ID || !env.TELEGRAM_USERBOT_API_HASH) {
    console.error('missing TELEGRAM_USERBOT_API_ID/HASH in .env');
    process.exit(1);
  }
  const apiId = Number(env.TELEGRAM_USERBOT_API_ID);
  const apiHash = env.TELEGRAM_USERBOT_API_HASH;

  await mkdir(SESSION_DIR, { recursive: true, mode: 0o700 });
  await writeProgress({ status: 'starting' });

  const storage = new StorageLocalStorage(SESSION_DIR);
  const client = new Client({
    storage,
    apiId,
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });

  console.log('[qr-auth] connecting...');
  await client.connect();
  console.log('[qr-auth] connected');

  const deadline = Date.now() + POLL_DEADLINE_MS;
  let attempt = 0;
  let currentQrUrl: string | null = null;

  while (Date.now() < deadline) {
    attempt++;
    let resp: { _: string; [k: string]: unknown };
    try {
      resp = (await client.invoke({
        _: 'auth.exportLoginToken',
        api_id: apiId,
        api_hash: apiHash,
        except_ids: [],
      } as unknown as Parameters<typeof client.invoke>[0])) as {
        _: string;
        [k: string]: unknown;
      };
    } catch (err) {
      console.error('[qr-auth] invoke error:', err);
      await writeProgress({ status: 'error', error: String(err) });
      throw err;
    }

    console.log('[qr-auth] resp._=', resp._);

    if (resp._ === 'auth.loginTokenSuccess') {
      console.log('[qr-auth] login success');
      await writeProgress({ status: 'success' });
      // Trust StorageLocalStorage to have persisted auth key.
      // Disconnect cleanly and exit.
      await client.disconnect();
      try {
        const me = await new Client({
          storage: new StorageLocalStorage(SESSION_DIR),
          apiId,
          apiHash,
          persistCache: true,
          transportProvider: transportProviderWebSocket({ wss: true }),
        }).getMe();
        console.log('[qr-auth] verified getMe:', me.username ?? me.firstName ?? me.id);
      } catch (err) {
        console.warn('[qr-auth] getMe verification failed (may need reconnect):', err);
      }
      console.log('[qr-auth] DONE');
      process.exit(0);
    }

    if (resp._ === 'auth.loginTokenMigrateTo') {
      console.log('[qr-auth] DC migrate to', resp.dc_id);
      // For DC migration we'd need to switch the client's DC and re-export.
      // MTKruto handles this internally for the high-level Client; for raw
      // invoke we'd need to use auth.importLoginToken on the new DC.
      // Keep it simple: log and continue — usually DC1 (default) works for
      // most users.
      await writeProgress({ status: 'migrate', dc_id: resp.dc_id });
      await new Promise((r) => setTimeout(r, 2000));
      continue;
    }

    if (resp._ === 'auth.loginToken') {
      const token = resp.token as Uint8Array;
      const expires = resp.expires as number;
      const url = tokenToTgUrl(token);

      if (url !== currentQrUrl) {
        currentQrUrl = url;
        await QRCode.toFile(QR_PATH, url, {
          errorCorrectionLevel: 'M',
          width: 480,
          margin: 2,
        });
        console.log('[qr-auth] new QR written to', QR_PATH);
        await writeProgress({
          status: 'awaiting_scan',
          attempt,
          qr_path: QR_PATH,
          expires_at: new Date(expires * 1000).toISOString(),
        });
      }

      // Poll: wait a short interval, then re-fetch token (which will return
      // loginTokenSuccess once user scans).
      const expiresInMs = expires * 1000 - Date.now();
      const sleepMs = Math.max(2000, Math.min(8000, expiresInMs - 2000));
      await new Promise((r) => setTimeout(r, sleepMs));
      continue;
    }

    console.warn('[qr-auth] unknown response:', resp);
    await new Promise((r) => setTimeout(r, 3000));
  }

  console.error('[qr-auth] deadline reached without login');
  await writeProgress({ status: 'timeout' });
  await client.disconnect();
  process.exit(1);
}

main().catch((err) => {
  console.error('[qr-auth] failed:', err);
  process.exit(1);
});
