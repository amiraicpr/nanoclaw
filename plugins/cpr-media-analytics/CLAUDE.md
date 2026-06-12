# CPR Media Analytics

Проект: автоматизированная система мониторинга медиапространства Ташкента для хокимията.

## Задачи проекта
- Сбор публикаций из новостных сайтов и Telegram-каналов Ташкента
- AI-анализ: сентимент, география, чиновники, типы проблем
- Генерация ежедневных аналитических отчётов
- Фокус-отчёты по конкретным инфоповодам, персонам, районам
- Автоматическая доставка в закрытый Telegram-канал

## Три скилла
- `/update` — быстрое обновление + статистика (cron каждые 4 часа)
- `/monitor` — полный цикл + ежедневный отчёт с "температурой города"
- `/focus` — анализ инфоповода (short/detailed режимы, с research через поисковики)

## Стек
Python 3.14 · Claude Haiku · Crawl4AI (headless) · Telethon · SQLite · Telegram Bot API

## Структура
- `src/collectors/` — сбор данных
- `src/analysis/` — AI-анализ
- `src/research/` — поисковики (DuckDuckGo, Yandex)
- `src/delivery/` — Telegram доставка
- `src/storage/` — SQLite
- `src/bot/` — standalone Telegram-бот для аналитиков
- `src/scheduler.py` — оркестрация
- `run.py` — CLI
- `config.yaml` — источники и настройки
- `.env` — API-ключи (в gitignore)

## Telegram-боты
- `@cpr_reporter_bot` — **Азиз Репортер**, AI-ассистент для команды (`python run.py bot`)
  - Claude Sonnet + tool_use с доступом к БД публикаций
  - Трёхуровневая память: диалог (SQLite), долгосрочная (факты), compaction (Haiku)
  - Whitelist по user ID: `config.yaml → bot → allowed_users`
  - Код: `src/bot/telegram_bot_service.py`
- `@milamini_ashot_bot` — личный бот через плагин Claude Code (полный доступ)
  - Конфигурация: `~/.claude/channels/telegram/`

## Важное
- Основной язык: **русский**
- Модель для анализа: **claude-3-haiku-20240307** (дешевле и быстрее Sonnet, достаточно качества)
- Telegram-канал отчётов: `reporter.chat_id` в config.yaml
- Фильтр в канал: только посты с `hokimiyat_related=1` (AI-определяет)
- БД SQLite: `data/cpr_analytics.db`
- Логи cron: `data/update.log`

## Facebook сборщики

Два независимых FB-коллектора в `src/collectors/`. Оба идут под одним
launchd-cron `com.cpr.facebook` (1 раз в день), вызываются из
`run_collect_facebook()`.

- **`facebook_apify.py`** — keyword search через actor `danek/facebook-search-ppr`.
  Конфиг: `facebook_apify` в config.yaml. Дешёвый ($1-2/мес), но низкий signal/noise.
  Сохраняет `comments_count` и `shares_count` в `posts`.
- **`facebook_groups_apify.py`** — групповой crawler (по умолчанию actor
  `apify/facebook-groups-scraper`). Конфиг: `facebook_groups_apify`. Требует
  cookies от Facebook-аккаунта через env var `FB_SESSION_COOKIES_JSON` (JSON-список
  cookie-объектов). При `save_top_comments: true` сохраняет topComments в таблицу
  `comments`. Список групп в `group_urls`.

Чтобы включить groups-collector: завести FB-аккаунт, экспортировать cookies
(EditThisCookie или DevTools → Application → Cookies → facebook.com), положить
весь набор в `.env` как `FB_SESSION_COOKIES_JSON='[{...},{...}]'`, заполнить
`group_urls` и поставить `enabled: true` в config.yaml.
