import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { MessageInRow } from './db/messages-in.js';

// Groq Whisper transcription. The OneCLI gateway injects the Authorization
// header for api.groq.com — no key is read or stored here. Language is
// auto-detected per clip (whisper-large-v3 handles Uzbek and Russian well),
// so a mixed ru/uz/en voice stream transcribes correctly without a forced lang.
const GROQ_URL = 'https://api.groq.com/openai/v1/audio/transcriptions';
const GROQ_MODEL = 'whisper-large-v3';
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
  const filename = att.name || 'audio.ogg';

  // Groq's transcription endpoint is OpenAI-compatible: multipart/form-data
  // with the audio file plus model/language fields. Do NOT set Content-Type
  // manually — fetch derives the multipart boundary from the FormData body.
  const form = new FormData();
  form.append('file', new Blob([audio], { type: contentType }), filename);
  form.append('model', GROQ_MODEL);
  // No 'language' field → whisper-large-v3 auto-detects (ru / uz / en / …).
  form.append('response_format', 'json');
  form.append('temperature', '0');

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

  let res: Response;
  try {
    res = await fetch(GROQ_URL, {
      method: 'POST',
      body: form,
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
    log(`Groq ${res.status}: ${txt.slice(0, 200)}`);
    return null;
  }

  const json = (await res.json().catch(() => null)) as { text?: string } | null;
  const transcript = (json?.text ?? '').trim();
  if (!transcript) {
    log('Groq returned empty transcript (silent or unintelligible audio?)');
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
