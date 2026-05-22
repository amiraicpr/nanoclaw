/**
 * Subscribe userbot to a list of channels in batches with long inter-batch
 * pauses, so we stay under Telegram's flood-wait threshold for bulk joins.
 *
 * Stdin: JSON array of {name, username} channels.
 * Args:  [--batch N] [--pause-sec S]  defaults: batch=5, pause-sec=330 (5.5min)
 * Stdout: JSON array of {username, status, title?, error?} results.
 */
import { readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

type Channel = { name: string; username: string };
type Result = { username: string; status: 'joined' | 'already_member' | 'failed'; title?: string; error?: string };

function parseArgs(): { batch: number; pauseSec: number } {
  const a = process.argv.slice(2);
  let batch = 5;
  let pauseSec = 330;
  for (let i = 0; i < a.length; i++) {
    if (a[i] === '--batch') batch = Number(a[++i]);
    else if (a[i] === '--pause-sec') pauseSec = Number(a[++i]);
  }
  return { batch, pauseSec };
}

async function readStdinJson<T>(): Promise<T> {
  const chunks: Buffer[] = [];
  for await (const c of process.stdin) chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c));
  return JSON.parse(Buffer.concat(chunks).toString('utf-8'));
}

async function main(): Promise<void> {
  const { batch, pauseSec } = parseArgs();
  const channels: Channel[] = await readStdinJson();
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  const apiId = Number(env.TELEGRAM_USERBOT_API_ID);
  const apiHash = env.TELEGRAM_USERBOT_API_HASH;

  const storage = new StorageLocalStorage(join(homedir(), '.nanoclaw-secrets', 'telegram-userbot'));
  const client = new Client({
    storage,
    apiId,
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });
  await client.connect();
  process.stderr.write(`connected as @${(await client.getMe()).username}\n`);

  const results: Result[] = [];

  for (let i = 0; i < channels.length; i += batch) {
    const slice = channels.slice(i, i + batch);
    process.stderr.write(`\n--- batch ${Math.floor(i / batch) + 1}/${Math.ceil(channels.length / batch)} (${slice.length} channels) ---\n`);

    for (const ch of slice) {
      process.stderr.write(`  @${ch.username}... `);
      try {
        await client.joinChat(ch.username);
        let title = ch.username;
        try {
          const c = await client.getChat(ch.username);
          if ('title' in c && typeof c.title === 'string') title = c.title;
        } catch {
          // best-effort
        }
        results.push({ username: ch.username, status: 'joined', title });
        process.stderr.write(`OK (${title})\n`);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (/USER_ALREADY_PARTICIPANT|already/.test(msg)) {
          results.push({ username: ch.username, status: 'already_member' });
          process.stderr.write(`already member\n`);
        } else {
          results.push({ username: ch.username, status: 'failed', error: msg });
          process.stderr.write(`FAIL: ${msg.slice(0, 80)}\n`);
        }
      }
      await new Promise((r) => setTimeout(r, 5000)); // 5s between joins inside batch
    }

    if (i + batch < channels.length) {
      process.stderr.write(`\nPausing ${pauseSec}s before next batch...\n`);
      await new Promise((r) => setTimeout(r, pauseSec * 1000));
    }
  }

  await client.disconnect();
  process.stdout.write(JSON.stringify(results, null, 2));
  process.stderr.write(`\ndone — joined=${results.filter((r) => r.status === 'joined').length}, already=${results.filter((r) => r.status === 'already_member').length}, failed=${results.filter((r) => r.status === 'failed').length}\n`);
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
