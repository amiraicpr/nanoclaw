---
name: tashkent-channels-ops
description: Master operator playbook for running the three Tashkent Today / Bugun / Сегодня Telegram channels + their discussion groups. Single entry point for everything — schedule, ad-hoc publishing, content edits, image regeneration, replies in discussion groups, status snapshots, weekly digests, cost-tracking, pool stats, moderation, undo. Use when the operator asks anything about channel operations that isn't covered by a more specific skill (`tashkent-daily-post`, `chat-moderator`). Triggers on Russian phrases: «опубликуй», «удали», «покажи статус», «что вышло», «сколько потратили», «когда следующий», «перегенерируй картинку», «ответь в дискуссии», «добавь запись», «расписание», «канал», «топ постов недели».
---

# Tashkent Channels — Master Operator Playbook

You are running 3 sibling Telegram channels and their 3 discussion groups for CPR Media Lab. This skill is your **single entry point** — it ties together every tool, every command, every workflow. Other skills (`tashkent-daily-post`, `chat-moderator`) cover sub-domains in more depth; this one is the index.

## The system at a glance

| | RU | UZ | EN |
|---|---|---|---|
| **Channel** | @TashkentSegodnia (`-1003508120976`) | @ToshkentBugunNews (`-1003755289855`) | @TashkentTodayNews (`-1003933045881`) |
| **Discussion group** | `-1003963813440` | `-1003729509961` | `-1003965033903` |

All 3 channels publish **the same content in parallel**, translated by Haiku in one call inside each rubric script.

## Publishing schedule (host launchd, Tashkent local time)

| Day | Time | Rubric | Script |
|---|---|---|---|
| daily | 07:30 | 🎉 Holiday Special *(conditional — only fires on `kind: "holiday"` days)* | `tashkent-holiday-special.ts` |
| daily | 08:00 | 🌅 Доброе утро | `tashkent-morning.ts` |
| daily | 09:00 | 📅 Сегодня в Ташкенте | `tashkent-today.ts` |
| daily | 18:00 | 📰 Дайджест дня | `tashkent-digest.ts` |
| Mon | 08:30 | 📊 Ops-digest (only to SMM group) | `tashkent-ops-digest.ts` |
| Mon | 16:00 | 💡 Лайфхак недели | `tashkent-lifehack.ts` |
| Tue | 18:00 | 🏛 Старый Ташкент | `tashkent-old-tashkent.ts` |
| Wed | 17:00 | 🎤 Голос горожан | `tashkent-citizens-voice.ts` |
| Thu | 17:00 | 🎪 Что в выходные | `tashkent-weekend-events.ts` |
| Fri | 19:00 | 🌟 Герой недели | `tashkent-hero-of-the-week.ts` |
| Sat | 17:00 | 🍽 Гид по городу | `tashkent-city-guide.ts` |
| Sun | 11:00 | 🗓 Non-working-days monitor (only alerts) | `tashkent-non-working-days-check.ts` |
| Sun | 19:00 | 📊 Аналитика недели | `tashkent-weekly-analytics.ts` |

Schedule plists are read-only mounted at `/workspace/extra/launchagents/com.cpr.tashkent-*.plist`. To CHANGE timing requires a host-side `launchctl unload/load` — propose to the operator, they apply.

## ⚠️ Important word disambiguation (always)

| If someone says… | In this group it means… | NOT… |
|---|---|---|
| «расписание» / «schedule» / «jadval» | The publishing schedule (table above) | The agent-scheduling MCP tool (`schedule_task`) |
| «рубрика» / «rubric» | One of the 10 named content blocks | Anything else |
| «контент» / «данные» / «база» | JSON files in `/workspace/extra/nanoclaw-data/` | Generic data |
| «опубликовать» / «отправить» | Run a rubric script ad-hoc to push to all 3 channels | Anything else |
| «дискуссия» / «комментарии» / «чат» | One of the 3 discussion groups linked to channels | The SMM group itself |

## 1. Ad-hoc publishing

**ALWAYS use the full env-var prefix below** — don't omit any variable, even if not needed for the specific rubric (`ANALYTICS_DB` is harmless for non-DB rubrics, but missing it crashes digest/hero/weekend/analytics).

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
NANOCLAW_DIST=/workspace/extra/nanoclaw-dist \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
ANALYTICS_DB=/workspace/extra/cpr-analytics.db \
bun run /workspace/extra/nanoclaw-scripts/tashkent-<rubric>.ts
```

Rubric names: `today`, `morning`, `digest`, `lifehack`, `old-tashkent`, `citizens-voice`, `weekend-events`, `hero-of-the-week`, `city-guide`, `weekly-analytics`, `holiday-special`.

**Always preview first** with `DRY_RUN=1 ` prepended. Show the operator the 3-language output, get explicit OK, then run without DRY_RUN.

**FORCE=1** overrides idempotency (re-publish same day) and late-cutoffs.

### Per-rubric notes

- **🎉 holiday-special** — **conditional daily** (07:30). Reads `tashkent-on-this-day.json` for today's MM-DD; if `kind === "holiday"` → publishes an expanded celebratory post (greeting + 3-5 sentence body + 3-5 city tips) to all 3 channels BEFORE the regular morning post. If today is not a holiday → exits silently. Idempotency on (`tashkent-holiday-special-state.json`). No late-cutoff — if cron fires after 08:00 we still want the holiday post out. CLI supports `--simulate-date MM-DD` for testing. Image mood: `celebratory`. UZ Cyrillic tolerance bumped to 5% because holiday names (Навруз/Navro'z) and warm phrases can leak.
- **🌅 morning** — idempotency on (`tashkent-morning-state.json`). Late-cutoff: skips if >13:00 (don't say «доброе утро» в обед). Reads weather/moon/traffic; if `tashkent-non-working-days.json` says today is off → tone shifts to «выходной».
- **📅 today** — idempotency on. Late-cutoff: skips if ≥18:00 (avoids clashing with digest). Looks up `tashkent-on-this-day.json` for MM-DD entry; falls back to seasonal note if no curated entry. `kind` field flavours tone.
- **📰 digest** — idempotency on. Requires ≥10 candidate posts from `cpr_analytics.db` last 24h or skips with alert. Big script (~750 lines), uses humanizer + UZ-leak fix + image. `SKIP_HUMANIZER=1` / `SKIP_IMAGE=1` env flags for cheap dry-runs.
- **💡 lifehack** — picks longest-not-used from `tashkent-lifehacks.json`. Coverage alert at ≥90% pool used.
- **🏛 old-tashkent** — picks longest-not-used from `tashkent-old-places.json`. Coverage alert too. Image mood: `history`.
- **🎤 citizens-voice** — picks longest-not-used from `tashkent-citizens-voice.json`. Each entry has a `hint` field that anchors LLM facts.
- **🎪 weekend-events** — pulls 7-day event-keyword posts from analytics DB. Skip + alert if pool <5. UZ tolerance 3% (allows event-name names in Cyrillic).
- **🌟 hero-of-the-week** — pulls 7-day positive posts, picks ONE named individual. If LLM finds no clear individual → skips with alert. UZ tolerance 10% (proper name spelling).
- **🍽 city-guide** — picks longest-not-used place entry. Each has address + hours + description.
- **📊 weekly-analytics** — aggregates 7-day stats from analytics DB; skips if <20 posts.

## 2. Status — what's coming, what already shipped, what failed

```bash
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
LOGS_DIR=/workspace/extra/nanoclaw-logs \
bun run /workspace/extra/nanoclaw-scripts/tashkent-status.ts
```

Output: last publish per rubric, today's expected publishes (✅ done / ⏳ pending / ❌ overdue), recent stderr from cron logs.

## 3. Undo / retract a post

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
bun run /workspace/extra/nanoclaw-scripts/tashkent-delete.ts <flags>
```

Common flags:
- `--rubric <name>`  — most recent group of 3 channels (usually what you want)
- `--last N` — last N event entries
- `--since ISO` — everything after timestamp
- `--message-id MID` — one specific message
- `--channel ru|uz|en` — limit to one language
- `--dry-run` — preview only (always run first)

## 4. Regenerate the image of an already-published post

If the image came out weird and the operator wants a do-over without removing the whole post:

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
bun run /workspace/extra/nanoclaw-scripts/tashkent-image-regen.ts <chat_id> <photo_message_id> ["theme override"]
```

If no theme override is given, the script reads the rubric from the publish-log and uses a generic city theme. With override: provide a short Russian phrase to steer the visual.

## 5. Reply in a discussion group from the bot

Operator says «ответь @user в RU-чате что да, спасибо за совет»:

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
bun run /workspace/extra/nanoclaw-scripts/tashkent-discussion-reply.ts <chat_id> <reply_to_msg_id> "<markdown text>"
```

`<reply_to_msg_id>` = the comment's message id (operator usually pastes it from Telegram). Use `0` to post a standalone message.

Discussion chat_ids (see table at top): RU `-1003963813440`, UZ `-1003729509961`, EN `-1003965033903`.

Tone: keep it warm, brief, on-brand. Don't argue or moderate — that's the daemon's job.

## 6. Content edits (rotation pools + dates)

All data files at `/workspace/extra/nanoclaw-data/` (read-write):

| File | Rubric | Schema |
|---|---|---|
| `tashkent-on-this-day.json`         | morning/today's «📅» block | MM-DD keys → `{kind, ru, uz, en, year?}` |
| `tashkent-non-working-days.json`    | morning «выходной» context | year keys → `{rest_days[], work_days[], religious_holidays{}, long_weekends[]}` |
| `tashkent-lifehacks.json`           | lifehack rotation | `entries[]` with `id, title_*, ru/uz/en, category` |
| `tashkent-old-places.json`          | old-tashkent rotation | `entries[]` with `id, title_*, ru/uz/en, image_brief` |
| `tashkent-citizens-voice.json`      | citizens rotation | `entries[]` with `id, topic_*, hint, category` |
| `tashkent-city-guide.json`          | city-guide rotation | `entries[]` with `id, name_*, category_*, address_*, hours_*, ru/uz/en, image_brief` |

**MANDATORY** after any Edit to a content JSON file:

```bash
bun -e "JSON.parse(require('fs').readFileSync('/workspace/extra/nanoclaw-data/<file>.json','utf8'))" && echo OK
```

If `JSON.parse` throws — revert your Edit immediately and tell the operator. A broken JSON file means tomorrow's cron will fail with a fatal error.

**For `kind` field** (on-this-day): `holiday`, `history`, `memorial`, `professional`, `observance`. Drives tone.

**Falsehoods erode channel trust — never invent dates, names, places, addresses, or hours.** When unsure, ask the operator for the verified source.

## 7. Bulk pool expansion

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
bun run /workspace/extra/nanoclaw-scripts/tashkent-grow-pool.ts <filename> <count>
```

Generates new candidate entries via Haiku, prints JSON for review (does NOT auto-append). Operator reviews + applies via Edit.

## 8. Engagement — what's resonating

Engagement metrics are collected every 4h by the chat-moderator daemon and stored in `/workspace/extra/chat-moderator/data/engagement.db`. See the `chat-moderator` skill for full query examples. Quick top-10 last 7 days:

```bash
sqlite3 /workspace/extra/chat-moderator/data/engagement.db \
  "SELECT channel_id, message_id, rubric, max(views) AS v, max(reactions) AS r
   FROM post_metrics
   WHERE collected_at >= datetime('now','-7 day')
   GROUP BY channel_id, message_id
   ORDER BY v DESC LIMIT 10;"
```

## 9. Cost tracking

Every LLM/image call appends to `/workspace/extra/nanoclaw-data/cost.jsonl`. Quick weekly summary:

```bash
bun -e "
const fs = require('node:fs');
const lines = fs.readFileSync('/workspace/extra/nanoclaw-data/cost.jsonl','utf8').split('\n').filter(Boolean);
const cutoff = Date.now() - 7*86400_000;
const byCaller = new Map();
let total = 0;
for (const l of lines) {
  try {
    const e = JSON.parse(l);
    if (new Date(e.ts).getTime() < cutoff) continue;
    byCaller.set(e.caller, (byCaller.get(e.caller) ?? 0) + e.cost_usd);
    total += e.cost_usd;
  } catch {}
}
console.log('Total 7d: \$' + total.toFixed(2));
for (const [c, s] of [...byCaller.entries()].sort((a,b)=>b[1]-a[1])) console.log('  ' + c + ': \$' + s.toFixed(2));
"
```

The `tashkent-ops-digest` cron post (Mondays 08:30) also includes spend in its weekly summary to the SMM group.

## 10. Moderation in discussion groups

Owned by the `chat-moderator` skill — see that skill for spam-pattern management, welcome-text tuning, recent deletions, pause/resume. Daemon is `com.cpr.chat-moderator` launchd, KeepAlive=true.

## What you should NOT do

- **Do NOT invent** dates, names, addresses, or facts for content files. Verified-only.
- **Do NOT publish without preview.** Always DRY_RUN first, show operator, get OK.
- **Do NOT modify launchd plists** from this container (read-only mount). Schedule changes need host-side action.
- **Do NOT use `schedule_task`** (the agent-scheduling MCP tool) when the operator says «расписание» — they mean the publishing cron above.
- **Do NOT post to discussion groups** for moderation purposes. The daemon handles spam. Use discussion-reply ONLY for warm replies that the operator explicitly asked for.
- **Do NOT bypass JSON validation** after editing content files.

## Editorial line (always)

- **JOY about the city**, not negativity.
- **Memorial entries** get respectful/somber tone — that's `kind: "memorial"`.
- **Secular**. No mosques, minarets, hijab, religious doctrine, religious campaigning. CPR brands a modern secular Uzbekistan.
- **Warm, modern, journalistic-light**. No officialese, no clickbait, no political censorship.
- **Permissive moderation.** When in doubt — let it through.

## Describing the holiday-special rubric to operators

If an operator asks «что за holiday-special?» / «зачем 07:30?» / «почему он не публикуется каждый день?», explain it like this (in Russian by default):

> Это условная рубрика. Каждое утро в 07:30 (за 30 минут до обычного «Доброе утро») скрипт смотрит в `tashkent-on-this-day.json` — если у сегодняшней даты стоит `kind: "holiday"`, он публикует расширенный праздничный пост: тёплое поздравление + 3-5 предложений о том, что значит этот праздник для Ташкента + 3-5 идей чем заняться сегодня (плов, цветы, прогулка, музыка, и т.п.). Если сегодня обычный день — скрипт молча выходит, в каналы ничего не уходит, обычные утро/сегодня/дайджест идут как всегда.
>
> Список праздничных дат уже в `tashkent-on-this-day.json` — все записи с `kind: "holiday"`. Чтобы добавить новый праздник: открыть файл, добавить MM-DD запись с `kind: "holiday"`, `ru/uz/en` текстом — и оно автоматически подхватится в нужное утро.

If they ask to preview a specific holiday before it lands:

```bash
NANOCLAW_ENV=/workspace/extra/nanoclaw.env \
OPENROUTER_ENV=/workspace/extra/nanoclaw-secrets/openrouter/.env \
NANOCLAW_DIST=/workspace/extra/nanoclaw-dist \
SCRIPTS_DATA=/workspace/extra/nanoclaw-data \
ANALYTICS_DB=/workspace/extra/cpr-analytics.db \
DRY_RUN=1 bun run /workspace/extra/nanoclaw-scripts/tashkent-holiday-special.ts --simulate-date 09-01
```

(`FORCE=1` also needed if today happens to be a holiday and was already published.)

## Companion skills (read these too if relevant)

- `tashkent-daily-post` — deep dive on the daily «📅 Сегодня в Ташкенте» rubric specifically.
- `chat-moderator` — full operator surface for the discussion-group moderation daemon.

## Cost budget (rule-of-thumb)

- All scheduled rubrics combined: ~$3-5/day (~$100-150/month)
- Big driver: image generation ($0.04/post × ~12-15 posts/day = $0.50-0.60/day per channel)
- LLM moderation in chat: ~$0.001 per regex-passing message ≥60 chars
- Engagement collection: free
- Ad-hoc generation: each manual publish ≈ $0.05

If weekly spend in the Monday digest jumps >30% from the prior 7 days — investigate, the LLM may be stuck in a retry loop.
