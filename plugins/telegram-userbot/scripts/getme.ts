/**
 * Sanity test for the saved userbot session — boots the MTKruto client and
 * calls getMe. Use after `setup-telegram-userbot-qr.ts` to verify the auth
 * actually took.
 */
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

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
  const me = await client.getMe();
  console.log('OK userbot:', { id: String(me.id), username: me.username, firstName: me.firstName });
  await client.disconnect();
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
