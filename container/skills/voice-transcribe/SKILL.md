---
name: voice-transcribe
description: Transcribe an audio file to text with Groq Whisper (whisper-large-v3), auto-detecting the language (Uzbek, Russian, English, …). Use to convert any audio/voice file (.oga/.ogg/.mp3/.m4a/.wav/.webm) into a written transcript on demand. Triggers on "расшифруй аудио", "переведи голосовое в текст", "транскрибируй", "audioни matnga o'gir", "transcribe this", "speech to text", "что в этой записи".
---

# Voice Transcribe — распознавание речи в текст

Превращает аудио-файл в текст через **Groq Whisper** (`whisper-large-v3`) с **автоопределением языка** — корректно работает с узбекским, русским, английским и смешанной речью.

> Входящие голосовые Telegram расшифровываются автоматически (конвейер `agent-runner/transcribe.ts` тоже использует Groq Whisper с автоопределением). Этот скилл нужен для **явной** расшифровки: файл из `/workspace`, пересланная запись, повторная транскрибация, длинный аудио-файл.

## When to invoke

- «расшифруй это аудио / голосовое», «переведи запись в текст», «транскрибируй», «что сказано в записи»
- пользователь прислал/указал аудио-файл и хочет текст
- нужно процитировать содержимое голосового дословно

**Не вызывать** для генерации голоса из текста — это обратная задача, см. скилл `voice-message`.

## Prerequisites

- Секрет **Groq** настроен в OneCLI vault c `hostPattern = api.groq.com` (инъекция `Authorization: Bearer {value}`). Ключ не хранится в коде/скилле — шлюз подставляет его к запросам на `api.groq.com`.
- Поддерживаемые форматы: flac, mp3, mp4, m4a, ogg, oga, opus, wav, webm. Лимит файла ~25 МБ (для большего — нарезать через ffmpeg).

## Workflow

```bash
AUDIO="$1"            # путь к аудио-файлу, например /workspace/agent/attachments/note.oga
[ -s "$AUDIO" ] || { echo "файл не найден: $AUDIO"; exit 1; }

# Authorization подставит OneCLI-шлюз по hostPattern api.groq.com.
# Язык не указываем → whisper-large-v3 определит сам (ru/uz/en/…).
curl -s -X POST "https://api.groq.com/openai/v1/audio/transcriptions" \
  -F "file=@${AUDIO}" \
  -F "model=whisper-large-v3" \
  -F "temperature=0" \
  -F "response_format=text"
```

- `response_format=text` → на выходе чистый текст транскрипта (без JSON-обёртки).
- Хочешь узнать, какой язык распознан, или таймкоды — поставь `response_format=verbose_json` и разбери поля `language` / `segments`.
- Нужно **заставить** конкретный язык (редко, для очень коротких/шумных клипов) — добавь `-F "language=uz"` (или `ru`, `en`). По умолчанию НЕ указываем — автоопределение надёжнее для смешанного потока.
- Файл > 25 МБ — сначала нарежь: `ffmpeg -i big.m4a -f segment -segment_time 600 -c copy part_%02d.m4a`, транскрибируй части, склей текст.

## Notes

- Whisper может вернуть пустую строку на тишине/шуме — это не ошибка.
