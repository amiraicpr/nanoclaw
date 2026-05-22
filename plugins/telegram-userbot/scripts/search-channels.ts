/**
 * Search Telegram public channels by keyword via `contacts.search`. Helps
 * recover correct usernames when the source document (Manbalar.docx) has
 * stale or wrong handles.
 *
 * Stdin: JSON array of search queries (strings).
 * Stdout: JSON array of {query, results: [{username, title, type, participants}]}.
 */
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

interface RawSearchResult {
  _: string;
  users?: Array<{ _: string; id?: number; username?: string; first_name?: string; last_name?: string }>;
  chats?: Array<{
    _: string;
    id?: number;
    title?: string;
    username?: string;
    participants_count?: number;
    broadcast?: boolean;
    megagroup?: boolean;
  }>;
}

async function readStdinJson<T>(): Promise<T> {
  const chunks: Buffer[] = [];
  for await (const c of process.stdin) chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c));
  return JSON.parse(Buffer.concat(chunks).toString('utf-8'));
}

async function main(): Promise<void> {
  const queries: string[] = await readStdinJson();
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

  const out: Array<{ query: string; results: Array<Record<string, unknown>> }> = [];

  for (const q of queries) {
    process.stderr.write(`searching "${q}"... `);
    try {
      const resp = (await client.invoke({
        _: 'contacts.search',
        q,
        limit: 8,
      } as unknown as Parameters<typeof client.invoke>[0])) as RawSearchResult;

      const chats = (resp.chats ?? []).map((c) => ({
        type: c.broadcast ? 'channel' : c.megagroup ? 'supergroup' : (c._ || 'chat'),
        username: c.username,
        title: c.title,
        participants_count: c.participants_count,
      }));

      out.push({ query: q, results: chats });
      process.stderr.write(`${chats.length} candidates\n`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      process.stderr.write(`FAIL: ${msg.slice(0, 80)}\n`);
      out.push({ query: q, results: [] });
    }
    await new Promise((r) => setTimeout(r, 1500));
  }

  await client.disconnect();
  process.stdout.write(JSON.stringify(out, null, 2));
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
