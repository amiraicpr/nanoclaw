/**
 * Scan recently-joined channels for voice/audio messages, download the most
 * recent one, send to Deepgram, print the transcript.
 *
 * Sanity test for the end-to-end voice pipeline once the userbot is
 * subscribed: userbot receives voice → file download → Deepgram transcribe →
 * text. Same path the channel adapter will run in production for inbound
 * voices.
 */
import { readFile, writeFile } from 'node:fs/promises';
import { homedir, tmpdir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

type SubscribeResult = { username: string; status: string; title?: string };

const DEEPGRAM_URL =
  'https://api.deepgram.com/v1/listen?model=nova-2&language=ru&punctuate=true&smart_format=true&detect_language=true';

async function transcribe(audio: Buffer, mime: string): Promise<string> {
  const res = await fetch(DEEPGRAM_URL, {
    method: 'POST',
    headers: { 'Content-Type': mime },
    body: audio,
  });
  if (!res.ok) throw new Error(`deepgram ${res.status}: ${await res.text()}`);
  const json = (await res.json()) as {
    results?: { channels?: Array<{ alternatives?: Array<{ transcript?: string }> }> };
  };
  return (json.results?.channels?.[0]?.alternatives?.[0]?.transcript ?? '').trim();
}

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

  let found: { ch: string; msgId: number; fileId: string; mime: string; durationSec?: number } | null = null;

  for (const ch of channels) {
    const msgs = await client.getHistory(ch.username, { limit: 50 });
    for (const m of msgs) {
      if (m.type === 'voice') {
        const v = m as unknown as { voice: { fileId: string; mimeType: string; duration: number } };
        found = {
          ch: ch.username,
          msgId: m.id,
          fileId: v.voice.fileId,
          mime: v.voice.mimeType,
          durationSec: v.voice.duration,
        };
        break;
      }
      if (m.type === 'audio') {
        const a = m as unknown as { audio: { fileId: string; mimeType: string; duration: number } };
        found = {
          ch: ch.username,
          msgId: m.id,
          fileId: a.audio.fileId,
          mime: a.audio.mimeType,
          durationSec: a.audio.duration,
        };
        break;
      }
    }
    if (found) break;
  }

  if (!found) {
    console.log('NO voice/audio messages found in last 50 msgs of any channel');
    await client.disconnect();
    return;
  }

  console.log(`Found voice in @${found.ch} msg=${found.msgId} duration=${found.durationSec}s mime=${found.mime}`);

  const outPath = join(tmpdir(), `userbot-voice-test.${found.mime.includes('opus') ? 'oga' : 'ogg'}`);
  const chunks: Uint8Array[] = [];
  for await (const chunk of client.download(found.fileId)) {
    chunks.push(chunk);
  }
  const buf = Buffer.concat(chunks);
  await writeFile(outPath, buf);
  console.log(`Downloaded ${buf.length} bytes to ${outPath}`);

  console.log('Sending to Deepgram...');
  const transcript = await transcribe(buf, found.mime);
  console.log('\n=== TRANSCRIPT ===');
  console.log(transcript || '(empty)');
  console.log('===\n');

  await writeFile(
    '/tmp/userbot-voice-test-result.json',
    JSON.stringify(
      { source: found, byteLength: buf.length, savedPath: outPath, transcript },
      null,
      2,
    ),
  );

  await client.disconnect();
}

main().catch((err) => {
  console.error('FAIL:', err);
  process.exit(1);
});
