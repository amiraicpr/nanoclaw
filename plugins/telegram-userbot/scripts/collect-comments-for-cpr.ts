/**
 * Telegram channel-post *comment* collector for the CPR media-analytics pipeline.
 *
 * Companion to `collect-for-cpr.ts` (which collects channel POSTS). Channels
 * with a linked discussion group expose per-post comment threads. The clean
 * native path is the raw MTProto `messages.getReplies(peer=channel,
 * msg_id=post)` call — it returns the comments for a single channel post
 * directly, without having to resolve/join the discussion supergroup or parse
 * forward headers. Verified working against @mufasa_mh.
 *
 * Stdin: JSON array of {name, username, id?} channels (CPR config.yaml format).
 * Args:  [--limit 30]            posts per channel scanned for comments
 *        [--max-comments 50]     comments fetched per post
 *        [--max-age-days 3]      only scan posts newer than this
 * Stdout: JSON array of comment rows:
 *   { post_external_id, channel_name, channel_username, comment_id,
 *     author, author_id, text, date, likes, is_reply }
 *   `post_external_id` matches CPR's `posts.external_id` (`tg_<chatId>_<msgId>`)
 *   so the Python side links each comment to its post with a single lookup.
 * Stderr: human-readable progress logs.
 */
import { homedir } from 'node:os';
import { join } from 'node:path';

import { Client, StorageLocalStorage, transportProviderWebSocket } from '@mtkruto/node';

import { readEnvFile } from '../../../src/env.js';

type ChannelSpec = { name: string; username?: string; id?: number };

type CommentRow = {
  post_external_id: string;
  channel_name: string;
  channel_username: string;
  comment_id: number;
  author: string | null;
  author_id: string | null;
  text: string;
  date: string;
  likes: number;
  is_reply: boolean;
};

function parseArgs() {
  const args = process.argv.slice(2);
  let limit = 30, maxComments = 50, maxAgeDays = 3;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--limit') limit = Number(args[++i]);
    else if (args[i] === '--max-comments') maxComments = Number(args[++i]);
    else if (args[i] === '--max-age-days') maxAgeDays = Number(args[++i]);
  }
  return { limit, maxComments, maxAgeDays };
}

async function readStdin(): Promise<ChannelSpec[]> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  return JSON.parse(Buffer.concat(chunks).toString('utf-8'));
}

function sumReactions(raw: any): number {
  const results = raw?.reactions?.results;
  if (!Array.isArray(results)) return 0;
  return results.reduce((acc: number, r: any) => acc + (r?.count || 0), 0);
}

async function main(): Promise<void> {
  const env = readEnvFile(['TELEGRAM_USERBOT_API_ID', 'TELEGRAM_USERBOT_API_HASH']);
  const { limit, maxComments, maxAgeDays } = parseArgs();
  const channels = await readStdin();
  process.stderr.write(`[tg-comments] channels=${channels.length} limit=${limit} max_comments=${maxComments} max_age_days=${maxAgeDays}\n`);

  const client = new Client({
    storage: new StorageLocalStorage(join(homedir(), '.nanoclaw-secrets', 'telegram-userbot')),
    apiId: Number(env.TELEGRAM_USERBOT_API_ID),
    apiHash: env.TELEGRAM_USERBOT_API_HASH,
    persistCache: true,
    transportProvider: transportProviderWebSocket({ wss: true }),
  });
  await client.connect();
  const cutoff = Date.now() - maxAgeDays * 24 * 60 * 60 * 1000;

  const out: CommentRow[] = [];

  for (const ch of channels) {
    const ref = (ch.username || ch.id) as string | number | undefined;
    if (!ref) continue;
    let peer: any;
    try {
      peer = await (client as any).getInputPeer(ref);
    } catch (e) {
      process.stderr.write(`[tg-comments]   ${ch.name}: cannot resolve peer, skip\n`);
      continue;
    }

    let posts: any[];
    try {
      posts = await client.getHistory(ref, { limit });
    } catch (e) {
      process.stderr.write(`[tg-comments]   ${ch.name}: getHistory FAIL ${String(e).slice(0, 80)}\n`);
      continue;
    }

    let postsWithComments = 0;
    let added = 0;
    for (const p of posts) {
      if (p.date * 1000 < cutoff) continue;
      try {
        const res: any = await client.invoke({
          _: 'messages.getReplies', peer, msg_id: p.id,
          offset_id: 0, offset_date: 0, add_offset: 0,
          limit: Math.min(maxComments, 100), max_id: 0, min_id: 0, hash: 0n,
        });
        const arr: any[] = res?.messages || [];
        if (arr.length === 0) continue;
        postsWithComments++;

        const users = new Map<string, string>();
        for (const u of res.users || []) {
          const name = [u.first_name, u.last_name].filter(Boolean).join(' ') || (u.username ? '@' + u.username : '');
          users.set(String(u.id), name);
        }
        const chatId = p.chat.id;
        for (const c of arr) {
          const text = c.message || '';
          if (!text || text.length < 2) continue;
          const uid = c.from_id?.user_id != null ? String(c.from_id.user_id) : null;
          out.push({
            post_external_id: `tg_${chatId}_${p.id}`,
            channel_name: ch.name,
            channel_username: ch.username || '',
            comment_id: c.id,
            author: uid ? (users.get(uid) || null) : null,
            author_id: uid,
            text,
            date: new Date(c.date * 1000).toISOString(),
            likes: sumReactions(c),
            is_reply: c.reply_to?.reply_to_msg_id != null,
          });
          added++;
        }
      } catch {
        // Posts without a linked discussion / comments disabled throw
        // (e.g. MSG_ID_INVALID). Expected — skip silently.
      }
    }
    process.stderr.write(`[tg-comments]   ${ch.name} (@${ch.username || ch.id}): ${postsWithComments} posts w/comments, +${added} comments\n`);
  }

  await client.disconnect();
  process.stdout.write(JSON.stringify(out));
  process.stderr.write(`[tg-comments] done, ${out.length} comments emitted\n`);
}

main().catch((err) => { process.stderr.write(`[tg-comments] FAIL: ${err}\n`); process.exit(1); });
