import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { MessageInRow } from './db/messages-in.js';

const DEEPGRAM_URL =
  'https://api.deepgram.com/v1/listen?model=nova-3&language=multi&smart_format=true&paragraphs=true';
const FETCH_TIMEOUT_MS = 30_000;

interface AttachmentLike {
  type?: string;
  mimeType?: string;
  name?: string;
  data?: string;
  localPath?: string;
  transcript?: string;
  transcribed?: boolean;
}

function log(msg: string): void {
  console.error(`[transcribe] ${msg}`);
}

function isVoice(att: AttachmentLike): boolean {
  if (att.transcribed) return false;
  if (att.type === 'voice' || att.type === 'audio') return true;
  if (att.mimeType?.startsWith('audio/')) return true;
  return false;
}

async function loadAudio(att: AttachmentLike): Promise<Buffer | null> {
  if (att.data) return Buffer.from(att.data, 'base64');
  if (att.localPath) {
    try {
      return await readFile(join('/workspace', att.localPath));
    } catch (err) {
      log(`failed to read ${att.localPath}: ${err instanceof Error ? err.message : String(err)}`);
      return null;
    }
  }
  return null;
}

async function transcribeOne(att: AttachmentLike): Promise<string | null> {
  const audio = await loadAudio(att);
  if (!audio) {
    log(`no audio bytes for attachment (type=${att.type}, mimeType=${att.mimeType}, hasData=${!!att.data}, hasLocalPath=${!!att.localPath})`);
    return null;
  }
  const contentType = att.mimeType || 'audio/ogg';

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

  let res: Response;
  try {
    res = await fetch(DEEPGRAM_URL, {
      method: 'POST',
      headers: { 'Content-Type': contentType },
      body: audio,
      signal: controller.signal,
    });
  } catch (err) {
    clearTimeout(timer);
    log(`fetch error: ${err instanceof Error ? err.message : String(err)}`);
    return null;
  }
  clearTimeout(timer);

  if (!res.ok) {
    const txt = await res.text().catch(() => '');
    log(`Deepgram ${res.status}: ${txt.slice(0, 200)}`);
    return null;
  }

  const json = (await res.json().catch(() => null)) as
    | { results?: { channels?: Array<{ alternatives?: Array<{ transcript?: string }> }> } }
    | null;
  const transcript = (json?.results?.channels?.[0]?.alternatives?.[0]?.transcript ?? '').trim();
  if (!transcript) {
    log('Deepgram returned empty transcript (silent or unintelligible audio?)');
    return null;
  }
  return transcript;
}

export async function transcribeVoiceInMessages(messages: MessageInRow[]): Promise<MessageInRow[]> {
  const out: MessageInRow[] = [];
  for (const msg of messages) {
    if (msg.kind !== 'chat' && msg.kind !== 'chat-sdk') {
      out.push(msg);
      continue;
    }

    let content: { text?: string; attachments?: AttachmentLike[]; [k: string]: unknown };
    try {
      content = JSON.parse(msg.content);
    } catch {
      out.push(msg);
      continue;
    }

    const atts = content.attachments ?? [];
    if (atts.length === 0 || !atts.some(isVoice)) {
      out.push(msg);
      continue;
    }

    const voiceIndices: number[] = [];
    atts.forEach((a, i) => {
      if (isVoice(a)) voiceIndices.push(i);
    });

    const transcripts = await Promise.all(voiceIndices.map((i) => transcribeOne(atts[i])));

    const newAtts = atts.map((att, i) => {
      const idx = voiceIndices.indexOf(i);
      if (idx === -1) return att;
      const t = transcripts[idx];
      const { data: _drop, ...rest } = att;
      return { ...rest, transcribed: true, transcript: t ?? '' };
    });

    const valid = transcripts.filter((t): t is string => !!t);
    const transcriptLine = valid.length > 0 ? `[voice transcript] ${valid.join(' ')}` : '';
    const newText = [content.text?.trim(), transcriptLine].filter(Boolean).join('\n');

    out.push({
      ...msg,
      content: JSON.stringify({ ...content, text: newText, attachments: newAtts }),
    });

    log(`message ${msg.id}: transcribed ${valid.length}/${voiceIndices.length} voice attachment(s)`);
  }
  return out;
}
