/**
 * Subscribe the userbot to a list of Telegram channels (by @username) and
 * report which joins succeeded. Pulls the channel list from CPR's config.yaml
 * plus a static "extras" set from the Manbalar source list.
 *
 * Idempotent: if already a member, the join returns gracefully and we
 * continue. Writes results to /tmp/userbot-subscribe-result.json.
 */
import { writeFile, readFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

// Hand-picked from CPR config.yaml + Manbalar.docx. Keep to public-channel
// usernames only; private/invite-link channels need a different join path.
const CHANNELS = [
  'povtash',
  'netipichniy_tashkent',
  'tashkenttodayuz',
  'kurbanoffnet',
  'platformauzb',
  'skartaris',
  'alimoff_uzb',
  'makarenko_channel',
  'insider_uz',
  'the_bakiroo',
  'latipovs_art',
  'tashkentvokrug',
  'Urik_guli',
  'kunuzofficial',
  'daryo',
  'gazetauz',
  'anhoruz',
  'qalampir',
  'podrobno',
  'kursivuz',
  'kapitaluz',
  'davletovuz',
  'xushnudbek',
  'nurbekalimov',
  'ecologuz',
  'huquqiyaxborot',
  'kompromatuzb',
  'kochakora',
  'mantiq_uzb',
  'potrebitel_uz',
  'kommunalka_uz',
  'xalqnazorati_uz',
  'yuliy_yusupov',
  'muxbirdaliev',
];

type Result = {
  username: string;
  status: 'joined' | 'already_member' | 'failed';
  title?: string;
  participants?: number;
  error?: string;
};

async function main(): Promise<void> {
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
  console.log('connected as', (await client.getMe()).username);

  const results: Result[] = [];

  for (const username of CHANNELS) {
    process.stdout.write(`@${username}... `);
    try {
      await client.joinChat(username);
      // joinChat returns void; fetch chat info separately to log the title.
      let title = username;
      try {
        const chat = await client.getChat(username);
        if ('title' in chat && typeof chat.title === 'string') title = chat.title;
      } catch {
        // best-effort enrichment only
      }
      results.push({ username, status: 'joined', title });
      console.log(`OK (${title})`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (/USER_ALREADY_PARTICIPANT|already/.test(msg)) {
        results.push({ username, status: 'already_member' });
        console.log('already member');
      } else {
        results.push({ username, status: 'failed', error: msg });
        console.log('FAIL:', msg.slice(0, 100));
      }
    }
    // Rate-limit: Telegram has flood-wait protection on bulk joins. Sleep
    // ~3s between each to stay safely under any thresholds.
    await new Promise((r) => setTimeout(r, 3000));
  }

  await writeFile(
    '/tmp/userbot-subscribe-result.json',
    JSON.stringify(results, null, 2),
  );

  const joined = results.filter((r) => r.status === 'joined').length;
  const already = results.filter((r) => r.status === 'already_member').length;
  const failed = results.filter((r) => r.status === 'failed').length;
  console.log(`\nSummary: joined=${joined}, already=${already}, failed=${failed}`);

  await client.disconnect();
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
