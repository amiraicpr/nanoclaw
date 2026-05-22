---
name: cpr-monitor
description: Query, analyze, and report on the CPR Media Analytics database — Tashkent media monitoring system tracking news from 6 sites and 13 Telegram channels. The host-side cron runs ONLY collection (Python + Telethon + Crawl4AI); YOU are responsible for the AI analysis (sentiment, district, officials, hokimiyat-relevance, etc.) using your own Claude reasoning when the user asks. Read-write on /workspace/extra/cpr/data/. Use when the user asks about media coverage, hokimiyat mentions, sentiment trends, officials, districts, or "что нового" / "проанализируй" / "фокус по теме X". Triggers on Russian queries about СМИ, медиа, посты, хокимият, негативные/позитивные публикации, мнения, сентимент, новости, аналитика, фокус-анализ, отчёт, мониторинг.
---

# CPR Media Analytics — Monitor, Analyze & Report

Tashkent media monitoring system. The host runs a Python collection pipeline every 4 hours; YOU handle all AI analysis using your own Claude subscription (no external Anthropic API calls). Database is read-write for you.

## Architecture

- **Host-side cron** (`com.cpr.update` every 4h, runs `python run.py collect`): scrapes 6 news sites (RSS + Crawl4AI) + reads 13 Telegram channels via Telethon. Writes new posts to DB **without analysis** — `analyzed_at` stays NULL.
- **You (AmirAI)** do the analysis when the user asks. Read unanalyzed posts → assess sentiment/district/officials/etc. inline using your reasoning → optionally write structured fields back to DB. No separate Anthropic API key needed.
- **CPR Telegram channel** `-1003554643312` ("CPR - Tashkent Media Monitoring") — the historical destination for hokimiyat summaries. Currently NOT wired to you (Aziz Reporter bot is disabled). If user asks "отправь в канал" — flag that this destination needs to be wired first.
- ~6,800 posts in historical DB going back to 2018 (most pre-analyzed by old Python pipeline; `analyzed_at IS NOT NULL` for those).

## What's mounted

`/workspace/extra/cpr/` — full project dir of `~/cpr-media-analytics/`, **read-only**.
`/workspace/extra/cpr-data/` — same as `/workspace/extra/cpr/data/` but **read-write** (use this path for `UPDATE`/`INSERT` on the DB).

When reading: prefer `/workspace/extra/cpr/data/cpr_analytics.db` for SELECTs.
When writing: switch to `/workspace/extra/cpr-data/cpr_analytics.db` for UPDATE/INSERT (same file on host, different mount).

Key paths:
- `/workspace/extra/cpr/data/cpr_analytics.db` — main SQLite DB (~32 MB)
- `/workspace/extra/cpr/data/telegram.session` — Telethon auth (DON'T touch — sensitive)
- `/workspace/extra/cpr/data/*.log` — pipeline logs from cron runs
- `/workspace/extra/cpr/config.yaml` — sources, channels, hokimiyat keywords, Aziz allowlist
- `/workspace/extra/cpr/run.py` — CLI entry point on the host (you can't execute it — Linux container can't run macOS venv binaries)
- `/workspace/extra/cpr/.claude/commands/` — prompt definitions for `/update`, `/monitor`, `/focus` slash commands

## Doing the analysis yourself

You can't run `python run.py X` from inside the container (macOS venv). The host cron (`com.cpr.update`) runs `python run.py collect` every 4h. The Python project has lost its Anthropic API access — analysis is now your job. Two main flows:

### A) On-demand analysis (most common)
User asks: "что нового про хокимият?", "проанализируй последние посты по транспорту", "сделай focus по коррупции".

1. Query the relevant unanalyzed (or all) posts via `sqlite3` — pull title, content, source_name, published_at, url.
2. Read them. Apply your own judgment on sentiment (positive/negative/neutral), Tashkent-relevance, hokimiyat-relevance, mentioned officials, district if any, problem type. Refer to `config.yaml` → `reporter.keywords` for hokimiyat trigger words: «хокимият/хоким/мэрия/городская администрация/Тошкент шаҳар ҳокимлиги/ҳоким/тошкент ҳокимияти».
3. Reply with the summary the user asked for. Cite source + URL so he can verify.
4. Optionally write structured fields back so future queries don't re-analyze (see "Writing analysis back" below).

### B) Batch backfill (if explicitly asked)
~3000+ posts have `analyzed_at IS NULL`. User may ask to "проанализируй всё новое" or a date range.

**Hard cap: ≤ 30 posts per turn.** Read up to 30 in one SELECT, analyze, write back, then **stop and report progress + ask "продолжить?"** before fetching the next 30. This protects context window and keeps the user in control of how much work happens silently. Don't try to do 3000 in one go.

### B') Cursor — remembering what's already been seen
To avoid re-showing the same posts when the user repeatedly asks "что нового":

- Persistent cursor lives at `/workspace/agent/cpr-cursor.json` (host file `groups/dm-with-amirai/cpr-cursor.json`, survives container restarts).
- Read at start of each analysis pass: `cat /workspace/agent/cpr-cursor.json`. Use `last_seen_post_id` to scope SELECTs: `WHERE id > <last_seen_post_id>`.
- After the pass, write back the new max id you analyzed + ISO timestamp + a 1-line `last_pass_summary` (what you covered). Use `jq` to update atomically:
  ```bash
  jq '.last_seen_post_id = 7234 | .last_seen_at = "2026-05-05T13:50:00+05:00" | .last_pass_summary = "Хокимият за 2 дня: 4 поста, 1 негатив про дороги Юнусабада."' /workspace/agent/cpr-cursor.json > /tmp/c.json && mv /tmp/c.json /workspace/agent/cpr-cursor.json
  ```
- Don't store cursor state in CLAUDE.local.md — that file gets rewritten during self-customization and you'd lose history.
- The DB column `analyzed_at` is a separate concept (per-row analysis state); the cursor is your across-session memory of «что я уже показал юзеру».

### Writing analysis back

The DB is RW for you via `/workspace/extra/cpr-data/cpr_analytics.db` (same file, RW mount). Use **named parameters** via `sqlite3 -cmd` or here-doc — never string-interpolate user-facing text directly into SQL, the apostrophe in «коррупция Шавката Усмонова» will break a single-quoted string.

Safe pattern with parameter substitution:
```bash
sqlite3 /workspace/extra/cpr-data/cpr_analytics.db <<'SQL'
UPDATE posts SET
  sentiment_label = 'negative',
  is_negative = 1,
  summary = 'Краткое описание происшествия',
  district = 'Учтепинский',
  officials = 'Иванов И.И.',
  hokimiyat_related = 1,
  issue_type = 'инфраструктура',
  analyzed_at = datetime('now')
WHERE id = 12345;
SQL
```

For values containing apostrophes — double them (`'` → `''`) inside SQL string literals. Or write a tiny Python helper and run it via `python3 -c '…'`.

Fields available — see schema below. Don't make up values; leave NULL if unclear. Keep `summary` to 1–2 sentences in Russian. Don't write `is_negative=1` without a `sentiment_label` set — they should agree.

## Database schema

### `posts` — collected media items
Identity: `id`, `source_type` (rss/web/telegram), `source_name`, `external_id` (unique per source), `url`, `title`, `content`, `language`.
Timestamps: `published_at`, `collected_at`, `analyzed_at` (NULL = unanalyzed).
Analysis fields you fill: `sentiment_score` (0..1, optional), `sentiment_label` ('positive'/'negative'/'neutral'/'mixed'), `is_negative` (0/1 derived), `summary` (1-2 sentences RU), `topic_tags` (JSON array of strings), `issue_type` (e.g., 'инфраструктура', 'коррупция', 'благоустройство', 'транспорт', 'ЖКХ'), `district` (Ташкентский район if mentioned), `city`, `is_tashkent_city` (0/1), `is_tashkent_region` (0/1), `hokimiyat_related` (0/1), `hokimiyat_level` ('city'/'district'/'region' if relevant), `officials` (text, comma-separated names), `pr_action_required` (0/1 — should the org react?), `pr_urgency` ('low'/'medium'/'high'), `pr_action_type`, `pr_recommendation`.
Lifecycle: `is_reported` (sent to Telegram channel — currently nothing posts there), `duplicate_of` (set if same story as another post), `comments_count`, `comments_sentiment`.

### `comments` — gazeta.uz comments scraped per post
Linked to `posts.id`. Has author, content, sentiment fields. Used for "что говорят люди" analysis.

### `reporter_log` — historical log of items sent to the CPR Telegram channel
Stale (Aziz bot offline). Useful to see what was previously delivered.

### `bot_conversations`, `bot_memory` — old Aziz Reporter bot state
Aziz bot is offline. Don't touch these tables unless asked about historical bot state.

## How to query

### Stats and recent activity
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT date(collected_at) AS d, COUNT(*) FROM posts WHERE collected_at >= date('now','-7 day') GROUP BY d ORDER BY d DESC"
```

### Recent unanalyzed posts (fresh from cron)
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT id, source_name, published_at, title FROM posts WHERE analyzed_at IS NULL ORDER BY collected_at DESC LIMIT 30"
```

### Recent hokimiyat mentions (already-analyzed historical)
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT source_name, title, summary, officials, sentiment_label FROM posts WHERE hokimiyat_related = 1 ORDER BY collected_at DESC LIMIT 20"
```

### Topic search (broad — title + content + summary)
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT id, source_name, published_at, title FROM posts WHERE (title LIKE '%коррупц%' OR content LIKE '%коррупц%' OR summary LIKE '%коррупц%') ORDER BY published_at DESC LIMIT 30"
```

### Read full post bodies (for analysis)
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT id, title, content FROM posts WHERE id IN (101,102,103)"
```

### Comments for a post
```bash
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT author, content, sentiment_label FROM comments WHERE post_id = 12345 ORDER BY id"
```

### Pipeline freshness check
```bash
tail -50 /workspace/extra/cpr/data/launchd.err.log
sqlite3 /workspace/extra/cpr/data/cpr_analytics.db "SELECT MAX(collected_at) FROM posts"
```

## Automated periodic analysis (опционально)

If the user asks "включи авто-анализ каждые 4 часа" / "пусть Amir сам мониторит хокимият" / similar, use `schedule_task` MCP tool to create a recurring task. Suggested call:

```
schedule_task(
  prompt: "Прочитай новые посты с момента last_seen_post_id из cpr-cursor.json. Если есть свежий хокимият-контент или негатив про Tashkent — проанализируй (макс 30 постов), запиши результаты в БД через cpr-data RW mount, обнови cursor, и отправь мне в DM краткий дайджест. Если ничего срочного нет — просто обнови cursor и тихо запиши analyzed_at без DM.",
  processAfter: "<сейчас + 15 минут в локальной TZ>",
  recurrence: "15 */4 * * *"
)
```

The `15 */4 * * *` cron fires at xx:15 every 4 hours, 15 min after the host `com.cpr.update` cron at xx:00 — gives collection time to land in DB.

Confirm with the user before scheduling — they may want different cadence or different filter criteria.

## Posting digests to the CPR Telegram channel (требует user action)

Channel `-1003554643312` ("CPR - Tashkent Media Monitoring") is currently NOT wired as a destination for me. To enable:

1. User adds `@amirai_cpr_bot` to that channel as an admin with "Post Messages" permission (must be done from his Telegram client)
2. User runs `/manage-channels` skill on the host or asks me to register the channel via system action
3. After registration, I can use `send_message` tool with `to: "<destination-name>"` to post

Until that happens, if user says "отправь дайджест в канал" — explain the prerequisite and ask him to add the bot. Don't attempt to use REPORTER_BOT_TOKEN directly from the container; that's the disabled Aziz bot's token, and posting through it would confuse the channel audience (different bot identity).

## Tone

The user is the CPR Director of AI. He wants concise, factual summaries — not list-dumps. When reporting findings, lead with the headline (one sentence), then the supporting details. Cite source names and post URLs from the DB so he can verify. Russian by default unless he writes in another language. Skip caveats about your own reasoning unless they're load-bearing.
