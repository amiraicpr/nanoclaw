/**
 * Diagnostic listener — subscribes the userbot to messages and prints each
 * one for 30 seconds. Use when the channel adapter looks silent: tells you
 * whether updates are reaching MTKruto at all, or whether routing/handlers
 * are eating them upstream.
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

  let count = 0;
  client.on('message', (ctx) => {
    const m = ctx.message;
    if (!m) return;
    count++;
    const text =
      m.type === 'text'
        ? m.text
        : 'caption' in m && typeof m.caption === 'string'
          ? m.caption
          : `[${m.type}]`;
    console.log(
      `#${count} chat=${m.chat.id} (${'title' in m.chat ? m.chat.title : m.chat.type}) ` +
        `from=${m.from?.id} threadId=${m.threadId ?? '-'} isTopicMessage=${m.isTopicMessage} ` +
        `text=${text.slice(0, 100)}`,
    );
  });

  await client.connect();
  console.log('connected, listening 30s...');
  await new Promise((r) => setTimeout(r, 30000));
  console.log(`total messages observed: ${count}`);
  await client.disconnect();
}

main().catch((err) => console.error('FAIL:', err));
