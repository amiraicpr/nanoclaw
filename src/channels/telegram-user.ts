/**
 * Telegram userbot channel adapter (MTKruto / MTProto user API).
 *
 * This is the user-API counterpart to `telegram.ts` (which speaks Bot API).
 * A userbot logs in as a regular Telegram account, so it sees all incoming
 * DMs and group messages where it's a member — no @-mention requirement,
 * no /start handshake.
 *
 * Session credentials live in ~/.nanoclaw-secrets/telegram-userbot/ — outside
 * the repo and never mounted into agent containers. A userbot session is
 * equivalent to full account access; do not expose it to agent processes.
 *
 * Initial authorization happens out-of-band via scripts/setup-telegram-userbot.ts.
 * The factory below refuses to start without a pre-existing session — auth
 * is interactive (SMS code + optional 2FA) and the service must not block on
 * a TTY at boot.
 */
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../env.js';
import { log } from '../log.js';
import { registerChannelAdapter } from './channel-registry.js';
import type { ChannelAdapter, ChannelSetup, InboundMessage, OutboundMessage } from './adapter.js';

const SESSION_DIR = join(homedir(), '.nanoclaw-secrets', 'telegram-userbot');

function hasExistingSession(): boolean {
  // StorageLocalStorage persists to JSON files inside the dir. Absence of the
  // dir = never authorized. We don't introspect file contents — that's
  // MTKruto's job.
  return existsSync(SESSION_DIR);
}

function platformIdToChatId(platformId: string): number | string {
  // Inbound platformIds are "telegram-user:<chatId>" — strip the prefix.
  const raw = platformId.split(':').slice(1).join(':');
  // MTKruto accepts either numeric peer ids or @usernames. Try parsing
  // numeric first; if it's not a clean integer, treat as username/string.
  const num = Number(raw);
  return Number.isFinite(num) && String(num) === raw ? num : raw;
}

function chatIdToPlatformId(chatId: number | string): string {
  return `telegram-user:${chatId}`;
}

function extractText(message: OutboundMessage): string {
  if (typeof message.content === 'string') return message.content;
  if (message.content && typeof message.content === 'object') {
    const c = message.content as { text?: string };
    if (typeof c.text === 'string') return c.text;
  }
  return '';
}

registerChannelAdapter('telegram-user', {
  factory: () => {
    const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
    if (!env.TELEGRAM_USERBOT_API_ID || !env.TELEGRAM_USERBOT_API_HASH) {
      log.debug('telegram-user adapter: env not set, skipping');
      return null;
    }
    if (!hasExistingSession()) {
      log.warn(
        'telegram-user adapter: no session at ' + SESSION_DIR + ' — run scripts/setup-telegram-userbot.ts to authorize',
      );
      return null;
    }

    const apiId = Number(env.TELEGRAM_USERBOT_API_ID);
    const apiHash = env.TELEGRAM_USERBOT_API_HASH;

    let client: Client | null = null;
    let connected = false;
    let selfId: number | null = null;

    const adapter: ChannelAdapter = {
      name: 'Telegram userbot',
      channelType: 'telegram-user',
      // Telegram supergroups with forum mode enabled carry messages on a
      // per-topic thread_id. Routing per topic = one session per topic, which
      // is what users expect when topics behave as separate conversations.
      // Plain DMs and non-forum groups carry no threadId; the router falls
      // through to the channel-only session in that case.
      supportsThreads: true,

      async setup(config: ChannelSetup): Promise<void> {
        const storage = new StorageLocalStorage(SESSION_DIR);
        client = new Client({
          storage,
          apiId,
          apiHash,
          persistCache: true,
          // See scripts/setup-telegram-userbot.ts — default TCP transport hangs;
          // WSS rides over 443/HTTPS which is reliable everywhere TLS works.
          transportProvider: transportProviderWebSocket({ wss: true }),
        });

        client.on('message', async (ctx) => {
          try {
            const msg = ctx.message;
            if (!msg || !msg.chat) return;
            if (selfId !== null && msg.from?.id === selfId) return;

            // Discriminated-union narrowing: only "text" carries .text;
            // media variants carry .caption. Other types (sticker, video-note,
            // service messages) have no readable text → skip them.
            let text = '';
            if (msg.type === 'text') text = msg.text;
            else if ('caption' in msg && typeof msg.caption === 'string') text = msg.caption;

            // from: ChatP — only private senders carry firstName/username.
            const from = msg.from;
            const senderName =
              from && from.type === 'private' ? from.firstName || from.username || null : from?.title || null;

            const chatId = msg.chat.id;
            const platformId = chatIdToPlatformId(chatId);
            // Forum-topic message: msg.threadId is the topic-root message id.
            // We pass it to the router as a string; the router treats it as
            // the third key in (channel, platform, thread) and gets a
            // per-topic session out of the box.
            const threadId = msg.isTopicMessage && typeof msg.threadId === 'number' ? String(msg.threadId) : null;
            const inbound: InboundMessage = {
              id: `telegram-user:${chatId}:${msg.id}`,
              kind: 'chat',
              content: {
                text,
                senderId: from?.id != null ? String(from.id) : null,
                sender: senderName || (from?.id != null ? String(from.id) : 'unknown'),
                senderName,
                threadId,
              },
              timestamp: new Date(msg.date * 1000).toISOString(),
            };
            await config.onInbound(platformId, threadId, inbound);
          } catch (err) {
            log.error('telegram-user inbound handler failed', { err });
          }
        });

        await client.start();
        connected = true;
        try {
          const me = await client.getMe();
          selfId = typeof me.id === 'number' ? me.id : Number(me.id);
          log.info('telegram-user adapter started', {
            self: me.username ?? me.firstName ?? me.id,
          });
        } catch (err) {
          log.warn('telegram-user getMe failed (continuing)', { err });
        }
      },

      async teardown(): Promise<void> {
        if (client && connected) {
          try {
            await client.disconnect();
          } catch (err) {
            log.warn('telegram-user disconnect failed', { err });
          }
        }
        client = null;
        connected = false;
      },

      isConnected(): boolean {
        return connected && client !== null && client.isConnected;
      },

      async deliver(
        platformId: string,
        threadId: string | null,
        message: OutboundMessage,
      ): Promise<string | undefined> {
        if (!client || !connected) {
          throw new Error('telegram-user adapter is not connected');
        }
        const text = extractText(message);
        if (!text) {
          log.warn('telegram-user deliver: empty text, skipping', { platformId });
          return undefined;
        }
        const chatId = platformIdToChatId(platformId);
        // For forum topics we carry the topic-root message id as threadId.
        // Telegram needs it back as `messageThreadId` so the reply lands in
        // the same topic instead of leaking into General.
        const messageThreadId = threadId ? Number(threadId) : undefined;
        const sent = await client.sendMessage(
          chatId,
          text,
          messageThreadId && Number.isFinite(messageThreadId) ? { messageThreadId } : undefined,
        );
        return String(sent.id);
      },
    };

    return adapter;
  },
});
