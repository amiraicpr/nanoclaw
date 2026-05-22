---
name: ai-news-digest
description: Daily AI news digest. DUAL MODE — morning (08:00 Tashkent, Telegram NEWS folder, 30h window) + evening (20:00, web EN sources). 6 categories — Models, Companies, Products, People, Trends, Relevant. Delivers personal digest to Shakhruz + lightweight brief to Mila telegram. Ingests top-5 stories to wiki/sources/.
---

# AI News Digest

Scan curated channels + web, synthesize stories with personal context, deliver concise briefing.

## Trigger

- Daily cron: 08:00 Tashkent (morning) + 20:00 (evening)
- On-demand: «новости», «сводка», «что нового в AI», «digest»

## Mode

| Mode | Time (UTC) | Sources | Output |
|---|---|---|---|
| Morning | 08:00 / 03:00 | NEWS folder Telegram, last 30h, 50 posts/channel | Full 6-section digest |
| Evening | 20:00 / 15:00 | Web search EN + TG last 12h | Top-3 stories + EN exclusives |

Evening web queries (run in parallel via parallel-search MCP):
- `"AI news today" site:techcrunch.com OR site:venturebeat.com`
- `"new AI model released" 2026`
- `"AI startup funding" 2026`
- `"OpenAI OR Anthropic OR Google DeepMind" announcement 2026`
- `"AI agent" product launch 2026`

## Prerequisites

- Telegram Scanner MCP (port 3002): `list_channels`, `get_messages`
- NEWS folder в Telegram (curated by Shakhruz)
- Wiki context for relevance

## Philosophy

Research assistant, not feed aggregator. Each digest answers: **What actually happened? Why should Shakhruz care? What's worth reading? Is a topic heating up?** After 2-min read — он знает что нужно знать, без открытия Telegram.

## Workflow

### 1. Gather raw material (Morning)

```
channels = list_channels()  # NEWS folder
posts = get_messages(channel=<id>, hours=30, limit=50)
```

Metadata: channel @username, time, full text, views/forwards/reactions, media, URL. Dump → `/workspace/group/ai-news/YYYY-MM-DD/raw-posts.json`.

### 2. Classify by type + entity category

**Type:** 🚀 Launch / 📊 Research / 💰 Business / 🏛️ Policy / 🎯 Tool / 💭 Opinion / 📢 Event / 🗞️ Meta-news.
Skip: memes без substance, продвижение неизвестных tools, chain forwards без added value.

**Entity (primary tag):**
- 🧠 **Models** — GPT-5, Claude 3.7, Llama 4
- 💰 **Companies** — funding, M&A, leadership, layoffs
- 🚀 **Products** — new tools, features, integrations
- 👤 **People** — Altman tweet, Karpathy post
- 📈 **Trends** — recurring themes, memes
- ⚡ **Relevant for us** — Claude Code bugs, Telegram API changes, NanoClaw stack

### 3. Deduplicate + score

Cluster по URL/event/paper. Keep most detailed primary, note channel coverage.

```
importance = channel_coverage(1-5)×3 + engagement(0-10)×2 + category_weight(1-10)×2 + personal_relevance(0-10)×3
```

Personal relevance: **+10** Claude/Anthropic/OctoFunnel/stack | **+8** Telegram Ads/bots/automation | **+7** sales funnels/AI for business | **+6** RU/UZ market | **+5** entrepreneur focus | **+3** general AI | **0** unrelated.

### 4. Trends

Compare против предыдущих дней (`ai-news/YYYY-MM-DD-1/digest.md` etc.). Topic heating up — 2-3 дня подряд covered + engagement растёт. Flag 🔥 + update `ai-news/trends.json`.

### 5. Translate EN → RU

EN-канал → headline RU (natural не literal), summary RU (synthesize), quotes original EN + RU перевод в скобках, footer `*EN источник: @channel*`, link исходный URL.

### 6. Synthesize briefing (6-section template)

```markdown
# AI-сводка <DD Month YYYY>
*Просканировано: N каналов, M постов | Отобрано: K историй*
*🌅 Утренний дайджест* (или *🌆 Вечернее обновление*)

## ⚡ Важно для нас
### 1. <story>
💡 **Почему важно:** <impact on NanoClaw/Mila/OctoFunnel>

## 🧠 Новые модели
- **<Model>** (company): <2 sentences>  📊 Benchmark: <если есть>  🔗 [Link]

## 💰 Бизнес
- **<Company>**: <event> — $XXX  🔗 [Link]

## 🚀 Продукты и запуски
### <Product>
<2-3 sentences>  🔗 [Link]

## 👤 Люди
- **<Person>**: <quote/action>  🔗 [Link]

## 📈 Тренды
- **"<trend>"** — <what, how widespread>  🔗 [Link]

## 🔥 Что греется (multi-day)
- **<Topic>** — N день подряд (flag if streak ≥ 3)

## 🎯 Action items
- [ ] <specific>
```

### 7. Deliver

**Quiet day:** scores < 30 OR пусто → НЕ слать. Log `wiki/log.md`: `## [date] digest | skipped (quiet, N posts, no important)`. Не fabricate importance.

Иначе → `send_message` приват Шахрузу. Telegram limit 4096 chars/msg, split по section breaks.

### 7b. Public publish (если public_publish:true)

Подготовь публичную версию для @ashotonline:
- Top 3-5 stories only (не всё из приватного)
- Personal tone («я вижу», «мне кажется»), each story 1-2 sentences + Ашот's take
- Без action items / weekly trends
- `#AIновости #YYYY_MM_DD` хэштеги
- Preview image 1280×720 → `/workspace/global/banners/{date}-ai-digest.jpg`

**MANDATORY:** прогнать через `humanizer-ru` skill перед публикацией. Без него канал звучит как generic AI feed.

```bash
cat > /tmp/digest-public.md <<'EOF'
<humanized public text>
EOF
bash /app/skills/telegram-publish/publish.sh post ashotonline /tmp/digest-public.md \
  /workspace/global/banners/{date}-ai-digest.jpg
```

Default post-moderation `--schedule=+1h`. Notify Шахрузу с scheduled_id, превью текста и commands («опубликуй сейчас» / «передвинь» / «замени X на Y» / «удали»). После публикации update `wiki/projects/channel/log.md`.

### 8. Wiki ingest (top-5 only)

Для top-5 stories дня — создай `wiki/sources/YYYY-MM-DD-ai-news-<slug>.md`:

```markdown
---
title: "<headline RU>"
type: source-summary
created: YYYY-MM-DD
tags: [ai-news, <topic-tags>]
ai-news:
  score: <importance>
  channels: [@ch1, @ch2]
  category: launch|research|business|policy|tool|opinion|event|meta
  language: ru|en
---

## Что произошло
<3-5 sentences RU>

## Контекст
<why it matters>

## Релевантность для Ашота
<personal connection to OctoFunnel, NanoClaw, projects>

## Источники
- Primary: [t.me link]
- Coverage: @ch1, @ch2
- EN original: [link]
```

Update `wiki/index.md` если новая категория. **Не ingest stories ниже top-5** — создаст шум.

### 8b. Entity cards

Для Companies/People stories:
1. Check `wiki/projects/inbox/ai-entities/<companies|people>/<slug>.md`
2. Exists → append «Последние новости» + update `last_updated`
3. Не exists + упомянуто 2+ дня подряд → создать card по README шаблону папки

Update `trends.json`:
```json
topics["<slug>"] = { "dates": {..., "YYYY-MM-DD": <count>}, "streak": <N>, "last_seen": "YYYY-MM-DD", "label": "..." }
```
Flag 🔥 if streak ≥ 3.

### 9. Archive + brief for Mila telegram

Save:
- `/workspace/group/ai-news/YYYY-MM-DD/digest.md`
- `raw-posts.json`, `scored-stories.json`
- `wiki/log.md`: `## [YYYY-MM-DD] digest | AI news (K stories, top: <headline>)`

Send lightweight brief к Mila Telegram (chat_jid `tg:-1003766101438`):
```
💡 Для поста в @ashotonline (на рассмотрение)
Топ-темы сегодня:
• <story 1> — [link]
• <story 2> — [link]
• <story 3> — [link]
Рекомендую тему: "<headline>" — хорошо заходит как <формат>.
```
SUGGESTION, не published — Channel сам решает.

## Schedule

```yaml
# Morning 08:00 Tashkent
- cron: "0 3 * * *"
  prompt: "Run ai-news-digest Mode=Morning. NEWS folder last 30h. Tag 6 categories. Deliver personal digest. Update entity cards. Ingest top-5 to wiki. Brief to Mila telegram. Skip if quiet."

# Evening 20:00 Tashkent
- cron: "0 15 * * *"
  prompt: "Run ai-news-digest Mode=Evening. Web search EN sources via parallel-search. Telegram last 12h. Top-3 + EN exclusives. Update trends.json. No wiki ingest."

# Weekly meta Sunday 19:00
- cron: "0 14 * * 0"
  prompt: "Weekly AI meta-digest from last 7 days/digest.md."
```

## Weekly meta-digest (Sunday 19:00)

Narrative arc недели — не сумма ежедневок. Aggregate stories из 7 days, cluster similar across days, rank by total coverage × avg relevance × recency.

Output:
```markdown
# Твоя неделя в AI: <DD-DD Month>

## 🎯 Главные темы недели
### 1. <topic>
<2-3 sentences: what, why, how evolved>
📅 Пик: <date> | Освещение: X дней подряд
🔗 [link1], [link2]
💡 **Итог:** <takeaway>

## 📊 Статистика
- Активный канал: @X (Y постов, Z в digests)
- Самая обсуждаемая: <topic> — N раз

## 🏆 Топ-каналы по релевантности
| Канал | Релевантных | Комментарий |

## 💾 Что пошло в wiki
<top-5 ingested with wiki links>

## 🔮 На следующую неделю
- <upcoming events>

## 🎯 Контент-рекомендации
<post ideas based on week's themes>
```

Save `/workspace/group/ai-news/weekly/YYYY-WW.md`.

## On-demand mode

«новости»/«сводка» в течение дня:
- Morning digest < 6h → линк/summary архивного
- > 6h → fresh "update" digest (только новые посты), пометь `*Обновление с утренней сводки*`

## Personal Relevance DB

`/workspace/group/ai-news/relevance-topics.md` — топики с весами (Critical/High/Mid/Low/Ignore). Update когда interests меняются (новый клиент/проект). Используется в Step 3 scoring.

## Quality Control

1. Каждая story — реальный t.me link (verify agent-browser если сомнение)
2. Нет дублей
3. Сканируемость — value за 2 мин чтения
4. Personal relevance объяснена — не «может быть полезно для бизнеса»
5. ≤ 4000 chars в primary message

Quiet day → минимальный digest «Сегодня спокойно в AI — ничего критичного. Мелкое: <1-2>». Лучше «ничего не было» чем fabricated importance.

## Anti-patterns

- ❌ Raw list всех постов (feed reader, не digest)
- ❌ «AI продолжает развиваться» generic summary
- ❌ Hallucinated channels без verification
- ❌ Personal relevance без specific connection
- ❌ Missing links
- ❌ Дубль story из 3 каналов
