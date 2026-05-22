/**
 * Headless Telegram channel collector for the CPR media-analytics pipeline.
 * Replaces Telethon's `collect_all_telegram_async` — Python calls this script,
 * parses JSON from stdout, then runs its own insert_post per item.
 *
 * Why bridge instead of port: Python's Telethon broke (session revoked by
 * "two IPs"). The replacement userbot account @amiraicpr has its session in
 * MTKruto's StorageLocalStorage format, not portable to Telethon. So the
 * collector stays in Python (for DB writes + scheduler), but Telegram I/O
 * runs through this Node helper that owns the MTKruto session.
 *
 * Stdin: JSON array of {name, username, id?} channels (CPR config.yaml format).
 * Args:  [--limit 50] [--max-age-days 2]
 * Stdout: JSON array of {source_name, external_id, title, content, url,
 *         published_at, language} ready for insert_post().
 * Stderr: human-readable progress logs.
 */
import { readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

type ChannelSpec = { name: string; username: string; id?: number };

type Post = {
  source_type: 'telegram';
  source_name: string;
  external_id: string;
  title: string;
  content: string;
  url: string;
  category: null;
  image_url: null;
  published_at: string;
  language: '';
};

function parseArgs(): { limit: number; maxAgeDays: number } {
  const args = process.argv.slice(2);
  let limit = 50;
  let maxAgeDays = 2;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--limit') limit = Number(args[++i]);
    else if (args[i] === '--max-age-days') maxAgeDays = Number(args[++i]);
  }
  return { limit, maxAgeDays };
}

async function readChannelsFromStdin(): Promise<ChannelSpec[]> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf-8'));
}

async function main(): Promise<void> {
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  const apiId = Number(env.TELEGRAM_USERBOT_API_ID);
  const apiHash = env.TELEGRAM_USERBOT_API_HASH;
  const { limit, maxAgeDays } = parseArgs();
  const channels = await readChannelsFromStdin();
  process.stderr.write(`[userbot-collect] channels=${channels.length} limit=${limit} max_age_days=${maxAgeDays}\n`);

  const storage = new StorageLocalStorage(
    join(homedir(), '.nanoclaw-secrets', 'telegram-userbot'),
  );
  const client = new Client({
    storage,
    apiId,
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });
  await client.connect();
  const cutoff = Date.now() - maxAgeDays * 24 * 60 * 60 * 1000;

  const posts: Post[] = [];

  for (const ch of channels) {
    const ref = ch.username || ch.id;
    if (!ref) {
      process.stderr.write(`[userbot-collect] ${ch.name}: no ref, skip\n`);
      continue;
    }
    let added = 0;
    let stale = 0;
    try {
      const msgs = await client.getHistory(ref as string | number, { limit });
      for (const m of msgs) {
        const ts = m.date * 1000;
        if (ts < cutoff) {
          stale++;
          continue;
        }
        let text = '';
        if (m.type === 'text') text = m.text;
        else if ('caption' in m && typeof m.caption === 'string') text = m.caption;
        if (!text || text.length < 10) continue;

        const chatId = m.chat.id;
        const title = text.split('\n', 1)[0].slice(0, 150);
        const username = ch.username;
        const url = username ? `https://t.me/${username}/${m.id}` : '';
        const publishedAt = new Date(ts).toISOString();

        posts.push({
          source_type: 'telegram',
          source_name: ch.name,
          external_id: `tg_${chatId}_${m.id}`,
          title,
          content: text,
          url,
          category: null,
          image_url: null,
          published_at: publishedAt,
          language: '',
        });
        added++;
      }
      process.stderr.write(
        `[userbot-collect]   ${ch.name} (@${ch.username || ch.id}): +${added} (skipped ${stale} stale)\n`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      process.stderr.write(`[userbot-collect]   ${ch.name}: FAIL ${msg.slice(0, 100)}\n`);
    }
  }

  await client.disconnect();
  process.stdout.write(JSON.stringify(posts));
  process.stderr.write(`[userbot-collect] done, ${posts.length} posts emitted\n`);
}

main().catch((err) => {
  process.stderr.write(`[userbot-collect] FAIL: ${err}\n`);
  process.exit(1);
});
