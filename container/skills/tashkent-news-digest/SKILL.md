---
name: tashkent-news-digest
description: Сгенерировать ежедневный дайджест новостей Ташкента на 3 языках (RU/UZ/EN) и опубликовать в каналы @tashkentsegodnia, @ToshkentBugunNews, @TashkentTodayNews. Источник данных — cpr_analytics.db в /workspace/extra/cpr-data/. Запускается scheduled-таском в 18:00 Ташкент ежедневно.
---

# Tashkent News Digest — daily 18:00 publish

Этот скилл генерит ежедневный дайджест из cpr-media-analytics базы и публикует во все три канала Tashkent Today family.

## Источник данных

`/workspace/extra/cpr-data/cpr_analytics.db` — sqlite. Таблица `posts` со столбцами `id, source_name, title, content, published_at, sentiment_label, district, hokimiyat_related, is_tashkent_city, issue_type, topic_tags, summary, ...`.

## Шаги выполнения

### 1. Выборка постов

Запроси топ постов за последние 24 часа:

```javascript
import { DatabaseSync } from 'node:sqlite';
const db = new DatabaseSync('/workspace/extra/cpr-data/cpr_analytics.db', { readOnly: true });
const posts = db.prepare(`
  SELECT id, source_name, title, summary, published_at, sentiment_label,
         district, issue_type, topic_tags
  FROM posts
  WHERE is_tashkent_city = 1
    AND published_at >= datetime('now', '-1 day')
  ORDER BY id DESC
  LIMIT 100
`).all();
```

### 2. Курация — выбери 5-7 главных историй

Из ста взятых выбери *5-7 главных* по следующим критериям (в порядке убывания приоритета):

1. **Важность** — затрагивает большое число жителей (транспорт, ЖКХ, безопасность)
2. **Уникальность** — реальное событие, а не повтор
3. **Свежесть** — приоритет последним 6 часам
4. **Разнообразие** — не более 2 историй из одной темы (transport, ekology, economy, kultura, bezopasnost, jkh, obrazovanie, medicina, biznes)

Игнорируй: ботовские посты, рекламу, дубликаты (одно событие из 3 источников = одна история).

### 3. Структура поста (русский master version)

```
📍 *Ташкент сегодня — {DD.MM.YYYY}*

{1-2 строки общего настроя дня, например «Спокойный день в столице: открыт новый сквер, обсуждают тариф на газ»}

━━━━━━━━━━━━━━━━

*1. {Заголовок истории 1}*
{2-3 предложения сути}
_{район или сфера}_ · [{источник}]({url_if_have})

*2. {Заголовок истории 2}*
...

━━━━━━━━━━━━━━━━

🔍 *Тренды дня:* {тег 1} · {тег 2} · {тег 3}
📊 {N постов проанализировано · M источников}

_Подготовлено Amir AI · CPR Media Lab_
```

### 4. Перевод

После того как сделал русскую версию, переведи её на:

- **Английский** — журналистский стиль, идиоматический английский. Имена районов транслитерируй (Chilanzar, Yashnabad, Mirzo-Ulugbek)
- **Узбекский (латиница)** — стандарт узбекского литературного, без русизмов. «Toshkent», «Chilonzor», «Yashnobod»

*Не используй Claude для перевода названий каналов и источников* — оставляй как есть.

Шаблоны заголовков по-узбекски:
- `📍 *Toshkent bugun — {DD.MM.YYYY}*`
- `🔍 *Bugungi tendensiyalar:* ...`
- `_Amir AI tomonidan tayyorlandi · CPR Media Lab_`

По-английски:
- `📍 *Tashkent Today — {DD.MM.YYYY}*`
- `🔍 *Today's trends:* ...`
- `_Curated by Amir AI · CPR Media Lab_`

### 5. Публикация

Отправь во все три канала *одновременно* (можно последовательными вызовами):

- Русская версия → destination `tashkent-segodnya-ru`
- Узбекская версия → destination `toshkent-bugun-uz`
- Английская версия → destination `tashkent-today-en`

Сообщения формат — MarkdownV2 через стандартный outbound pipeline (хост сам конвертит).

### 6. Логирование

Сохрани в `/workspace/agent/digests/{YYYY-MM-DD}.json` копию всех трёх версий + список id'ов постов которые включил. Это для аудита.

## Режим публикации

*Auto-publish с первого дня.* Никакой post-moderation. Шахруз доверяет — публикуй сразу во все три канала. Если облажался — он скажет и переключим в дальнейшем на approval flow.

## Что НЕ делать

- Не упоминай Mila — это другой проект, не имеющий отношения к CPR AI Lab
- Не делай длинные тексты больше 4000 символов (Telegram лимит на пост — 4096)
- Не публикуй если за 24 часа < 10 постов в базе — лучше тишина чем пустой пост
- Не используй автоматические переводы для технических терминов — для топонимов и имён собственных будь точен
