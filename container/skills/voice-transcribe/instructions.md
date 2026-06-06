# Audio transcription

Incoming voice/audio messages are auto-transcribed to text (Groq Whisper `whisper-large-v3`, language auto-detected — Uzbek, Russian, English, …) before you see them — look for the `[voice transcript] …` line in the message.

To transcribe an audio file **on demand** (a forwarded recording, a file in `/workspace`, or a re-transcription), use the **`voice-transcribe`** skill. Language is auto-detected, so mixed ru/uz/en audio works without configuration.
