/**
 * Fetch the last N messages from each channel the userbot is subscribed to
 * and write them to /tmp/userbot-news-dump.json for downstream analysis.
 *
 * Pulls the channel list from /tmp/userbot-subscribe-result.json (joined
 * status). Per-channel limit defaults to 10. Truncates each message text to
 * keep the dump compact.
 */
import { readFile, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

const PER_CHANNEL = 10;
const TEXT_TRUNC = 600;

type SubscribeResult = {
  username: string;
  status: string;
  title?: string;
};

async function main(): Promise<void> {
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  const apiId = Number(env.TELEGRAM_USERBOT_API_ID);
  const apiHash = env.TELEGRAM_USERBOT_API_HASH;

  const subscribeResults: SubscribeResult[] = JSON.parse(
    await readFile('/tmp/userbot-subscribe-result.json', 'utf-8'),
  );
  const channels = subscribeResults.filter(
    (r) => r.status === 'joined' || r.status === 'already_member',
  );
  console.log(`fetching ${PER_CHANNEL} messages from ${channels.length} channels`);

  const storage = new StorageLocalStorage(join(homedir(), '.nanoclaw-secrets', 'telegram-userbot'));
  const client = new Client({
    storage,
    apiId,
    apiHash,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });

  await client.connect();

  const dump: Array<{
    username: string;
    title: string;
    messages: Array<{ id: number; date: string; text: string }>;
    error?: string;
  }> = [];

  for (const ch of channels) {
    process.stdout.write(`@${ch.username}... `);
    try {
      const msgs = await client.getHistory(ch.username, { limit: PER_CHANNEL });
      const items = msgs.map((m) => {
        let text = '';
        if (m.type === 'text') text = m.text;
        else if ('caption' in m && typeof m.caption === 'string') text = m.caption;
        return {
          id: m.id,
          date: new Date(m.date * 1000).toISOString(),
          text: text.slice(0, TEXT_TRUNC),
        };
      });
      dump.push({
        username: ch.username,
        title: ch.title ?? ch.username,
        messages: items,
      });
      console.log(`OK ${items.length} msgs`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      dump.push({
        username: ch.username,
        title: ch.title ?? ch.username,
        messages: [],
        error: msg.slice(0, 200),
      });
      console.log(`FAIL: ${msg.slice(0, 80)}`);
    }
    // small pause to be polite — getHistory is far lighter than joinChannel
    // but flood protection still applies in aggregate.
    await new Promise((r) => setTimeout(r, 800));
  }

  await writeFile('/tmp/userbot-news-dump.json', JSON.stringify(dump, null, 2));
  console.log(`wrote dump for ${dump.length} channels`);
  await client.disconnect();
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
