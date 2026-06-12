import { join } from 'node:path';
import { homedir } from 'node:os';
import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';
import { readEnvFile } from '../src/env.js';

const TARGETS = [
  { username: '@ToshkentBugunNews', path: '/tmp/av-pro-uz-512.png', label: 'UZ' },
  { username: '@TashkentSegodnia', path: '/tmp/av-pro-ru-512.png', label: 'RU' },
];

async function main() {
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  const client = new Client({
    storage: new StorageLocalStorage(join(homedir(), '.nanoclaw-secrets', 'telegram-userbot')),
    apiId: Number(env.TELEGRAM_USERBOT_API_ID),
    apiHash: env.TELEGRAM_USERBOT_API_HASH,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });
  await client.connect();
  console.log('connected as @' + (await client.getMe()).username);
  for (const { username, path, label } of TARGETS) {
    try {
      // Pause between uploads — PHOTO_FILE_MISSING shows up when the
      // server hasn't fully ingested the previous upload's file id yet.
      await new Promise((r) => setTimeout(r, 3000));
      await client.setChatPhoto(username, path as any);
      console.log(`✅ ${label} ${username} — ok`);
    } catch (err) {
      console.error(`❌ ${label} ${username} — ${err instanceof Error ? err.message : String(err)}`);
    }
  }
  await client.disconnect();
}
main().catch((e) => { console.error('fatal:', e); process.exit(1); });
