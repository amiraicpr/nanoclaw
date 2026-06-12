---
name: tashkent-daily-post
description: Operate the daily «Сегодня в Ташкенте» / «Bugun Toshkentda» / «Today in Tashkent» rubric — a host-side cron-driven daily card that publishes a curated date entry (or seasonal fallback) to three sibling Telegram channels at 09:00 Tashkent. Use when the operator says «опубликуй сегодняшний пост», «покажи превью», «удали сегодняшний», «когда следующий», «добавь дату X в календарь», «что в файле on-this-day», or anything else touching the daily rubric. Triggers on Russian phrases: «сегодня в Ташкенте», «ежедневный пост», «карточка дня», «превью», «опубликуй вручную», «удали», «откати», «контент на дату», «календарь дат».
---

# «Сегодня в Ташкенте» — Daily Rubric Operator Skill

This skill describes the **daily post product** «Сегодня в Ташкенте» / «Bugun Toshkentda» / «Today in Tashkent» — what it is, how it runs, and how you (the operator-facing agent) should help the team manage it.

## What it is

One short, curated card published every day at **09:00 Tashkent** to all three sibling channels:

| Lang | Channel | Bot API chat_id |
|---|---|---|
| RU | @TashkentSegodnia | -1003508120976 |
| UZ | @ToshkentBugunNews | -1003755289855 |
| EN | @TashkentTodayNews | -1003933045881 |

The post is a date anchor — either a **verified historical event / holiday / observance** from `tashkent-on-this-day.json` (when MM-DD matches a curated entry), or a **seasonal reflection** generated on the fly (when no curated entry exists for today). It is decoupled from the morning post (08:00) which only handles greeting / weather / moon / traffic.

## Where it lives

- **Script:** `/workspace/extra/nanoclaw/scripts/tashkent-today.ts` (read-only mount)
- **Cron (host launchd):** `com.cpr.tashkent-today`, fires daily at 09:00 Tashkent local time
- **Content store:** `/workspace/extra/nanoclaw-data/tashkent-on-this-day.json` (read-write)
- **Idempotency state:** `/workspace/extra/nanoclaw-data/tashkent-today-state.json` (read-write)
- **Publish log:** `/workspace/extra/nanoclaw-data/published-posts.jsonl` (appended after each publish)

## Reliability features (already built in)

The script is treated as a product, not a one-shot. Each run:

1. **Idempotency** — won't re-publish for the same calendar date in Tashkent local time. Override with `FORCE=1`.
2. **QC pre-flight** — checks for empty content, sane length, Cyrillic in UZ (hard reject), banned-word sentinels (religious imagery, etc.).
3. **Dedup** — 3-word shingle overlap >70% against the last 7 days' RU body → skip + alert admin.
4. **Retry with backoff** — Telegram 429s retried up to 3 times honoring `retry_after`.
5. **Admin alert** — any unrecoverable error pings admin DM (chat_id 33823108) via the bot.
6. **Partial-failure tolerance** — if 1 of 3 channels fails, the other 2 still publish; admin gets a partial-failure note.
7. **Kind-aware tone** — `kind` field on entry (`holiday`, `history`, `memorial`, `professional`, `observance`) steers the LLM tone and image mood.
8. **UZ polish pass** — second Haiku call rewrites broken Uzbek; if Cyrillic remains it falls back to the draft.

## Action surface (what operators can ask you to do)

Translate operator requests into the right bash command. **Always confirm with the operator before a real publish** — these go to public channels.

### 1) Preview today's post (no publish)

```bash
DRY_RUN=1 \
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
NANOCLAW_DIST=/workspace/extra/nanoclaw-dist \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
ANALYTICS_DB=/workspace/extra/cpr-analytics.db \
bun run /workspace/extra/nanoclaw-scripts/tashkent-today.ts
```

**Always include ALL env vars** — even for rubrics that don't read the analytics DB. Dropping `ANALYTICS_DB` for DB-driven rubrics (digest/hero/weekend/analytics) causes a fatal «unable to open database file» error.

Prints all 3 language versions to stdout + saves the image to `/tmp/today-<ts>.png`. Read it and show the operator before they decide whether to publish.

### 2) Publish today's post immediately

Same command WITHOUT `DRY_RUN=1`. If today was already published, add `FORCE=1`:

```bash
FORCE=1 \
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
NANOCLAW_DIST=/workspace/extra/nanoclaw-dist \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
ANALYTICS_DB=/workspace/extra/cpr-analytics.db \
bun run /workspace/extra/nanoclaw-scripts/tashkent-today.ts
```

⚠️ Always run preview first and show the operator. Confirm before invoking the publish command.

### 3) Show status — when's the next post? What's already out today?

Use the unified status command — answers «когда последний выпуск?», «что сегодня уже вышло?», «что должно было выйти но не вышло?» in one shot:

```bash
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
LOGS_DIR=/workspace/extra/nanoclaw/logs \
bun run /workspace/extra/nanoclaw-scripts/tashkent-status.ts
```

Output: last publish per rubric, today's expected publishes (✅ done / ⏳ pending / ❌ overdue), recent stderr from cron logs. Read it and summarize for the operator naturally.

For just today's rubric: see step 8 to grep publish-log.

### 4) Delete / retract today's published post

Use the retraction utility:

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
bun run /workspace/extra/nanoclaw-scripts/tashkent-delete.ts --rubric today --dry-run
```

Preview shows what will be deleted across all 3 channels. Confirm with operator, then re-run without `--dry-run`. Add `--channel ru|uz|en` to limit to one channel.

### 5) Add a date to the calendar

Operator says «добавь дату 15 марта про X». Read `tashkent-on-this-day.json`, append a new entry keyed by MM-DD with these fields:

```json
"03-15": {
  "kind": "history",
  "year": 2010,
  "ru": "Russian body, 1-3 sentences, verified facts...",
  "uz": "Uzbek (Latin) body...",
  "en": "English body..."
}
```

`kind` must be one of: `holiday`, `history`, `memorial`, `professional`, `observance`. **Falsehoods erode channel trust — never invent dates or facts.** If unsure, decline and ask the operator to provide the verified source.

**MANDATORY** after any Edit to a content JSON file (`tashkent-on-this-day.json`, `tashkent-lifehacks.json`, etc.):

```bash
bun -e "JSON.parse(require('fs').readFileSync('/workspace/extra/nanoclaw-data/tashkent-on-this-day.json','utf8'))" && echo OK
```

If `JSON.parse` throws — revert your Edit immediately and tell the operator. A broken JSON file means tomorrow's cron will fail to read content and the script will exit with a fatal error (admin gets alert, but the publish is lost).

### 6) List what's in the calendar

```bash
bun -e "const d=require('/workspace/extra/nanoclaw-data/tashkent-on-this-day.json'); for(const [k,v] of Object.entries(d).sort()){ if(k==='_comment')continue; console.log(k, '['+v.kind+']', v.ru?.slice(0,60)); }"
```

Returns one line per MM-DD with kind and snippet.

### 7) Edit an existing entry

Use the `Edit` tool on `/workspace/extra/nanoclaw-data/tashkent-on-this-day.json`. Show the diff before saving. Re-validate JSON parses after.

### 8) Where's the publish log?

`/workspace/extra/nanoclaw-data/published-posts.jsonl` — one line per channel per publish. Filter for today's rubric:

```bash
grep '"rubric":"today"' /workspace/extra/nanoclaw-data/published-posts.jsonl | tail -3
```

## What you should NOT do

- **Do not** invent dates or facts for the `on-this-day` calendar. Verified-only.
- **Do not** modify launchd plists from this container — they live at `/workspace/extra/launchagents/` as read-only. Schedule changes are a host-side operation.
- **Do not** edit `tashkent-today-state.json` casually — that's what protects against double-publish. Touch it only if explicitly asked to reset.
- **Do not** publish without showing a preview to the operator first.
- **Do not** include religious imagery (mosques, minarets, hijab, etc.) in any entry body or image_brief — CPR brand is secular.

## Editorial line (non-negotiable)

- **JOY about the city**, not negativity. Positive-first scoring.
- **Memorial entries** (earthquake, Pakhtakor crash, Shastri) get respectful/somber tone — that's what `kind: "memorial"` is for.
- **Secular**. No religious symbols or doctrine.
- **Warm, modern, journalistic-light**. No officialese.

## Cost

Each publish: ~1 Haiku call (~$0.003) + 1 Gemini image (~$0.04). Total ≈ $0.045 per day, or ~$16 per year.

## Health check

If the cron fires and partial-failure or fatal-error path is hit, the operator (and admin) get a DM from `@amirai_cpr_bot`. No external monitoring needed — Telegram is the channel for both content and ops alerts.
