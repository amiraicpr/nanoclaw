# CPR Media Analytics

Автоматизированная система мониторинга медиапространства Ташкента для хокимията.

Собирает публикации из 25+ источников (новостные сайты, Telegram-каналы), анализирует через AI (сентимент, география, чиновники, типы проблем), доставляет в Telegram-канал отчёты.

---

## Возможности

- **6 новостных сайтов:** kun.uz, podrobno.uz, gazeta.uz, qalampir.uz, daryo.uz, anhor.uz
- **13 Telegram-каналов:** блогеры, инсайдеры, городские чаты Ташкента
- **Research mode:** автоматический поиск в DuckDuckGo/Yandex по инфоповоду, загрузка новых статей в базу
- **AI-анализ** каждого поста через Claude Haiku: сентимент, район Ташкента, упомянутые чиновники с контекстом, тип проблемы (15 категорий), summary
- **Анализ комментариев** с gazeta.uz: индивидуальный сентимент, жалобы, вопросы, предложения
- **Дедупликация** по word-overlap заголовков за один день
- **Ежедневный отчёт** с "температурой города" X/10
- **Фокус-отчёты** по теме, персоне, району или проблеме
- **Автоматический cron** каждые 4 часа

---

## Три скилла Claude Code

### `/update` — быстрое обновление
Сбор → анализ → краткая статистика в Telegram. Запускается по cron каждые 4 часа.

### `/monitor` — полный цикл + ежедневный отчёт
Всё что делает `/update` + отправка саммари каждой хокимият-публикации + аналитический отчёт с температурой города.

### `/focus` — анализ по инфоповоду
Два режима:
- `short` — быстрый отчёт по локальной базе (10-30 сек)
- `detailed` — предварительный research через поисковики + загрузка новых статей + расширенный отчёт с хронологией, позициями сторон, рисками, рекомендациями (1-3 минуты)

Примеры:
```bash
python run.py focus коррупция
python run.py focus "путепровод Буюк ипак йули" --mode detailed
python run.py focus Мирзиёев --type person --mode detailed
python run.py focus Учтепинский --type district
```

---

## Установка

### 1. Клонировать репозиторий

```bash
git clone git@github.com:shakhruz/cpr-media-analytics.git
cd cpr-media-analytics
```

### 2. Python окружение

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
crawl4ai-setup  # устанавливает headless Chromium
```

### 3. Настроить `.env`

Скопируй `.env.example` в `.env` и заполни:

```
ANTHROPIC_API_KEY=sk-ant-...
REPORTER_BOT_TOKEN=<token от BotFather>
TELEGRAM_API_ID=<id от https://my.telegram.org>
TELEGRAM_API_HASH=<hash от https://my.telegram.org>
```

### 4. Авторизация Telethon (один раз)

```bash
python run.py telegram-auth
```

Введи номер телефона и код из Telegram. Сессия сохранится в `data/telegram.session`.

**Важно:** аккаунт должен быть подписан на все Telegram-каналы из `config.yaml`.

### 5. Конфигурация

Отредактируй `config.yaml`:
- `rss_sources`, `web_sources`, `telegram_channels` — список источников
- `reporter.chat_id` — ID Telegram-канала для отчётов
- `analysis.model` — модель для AI-анализа

### 6. Первый запуск

```bash
python run.py monitor
```

### 7. Автоматизация через cron

```bash
crontab -e
```

Добавить:
```
13 */4 * * * /полный/путь/к/cpr-media-analytics/scripts/run_update.sh
```

---

## Архитектура

```
src/
├── collectors/          # сбор данных
│   ├── rss_collector.py      # feedparser
│   ├── web_scraper.py        # Crawl4AI headless
│   ├── telegram_collector.py # Telethon MTProto
│   ├── comments.py           # парсинг комментариев gazeta.uz
│   └── utils.py              # strip_html, parse_date
├── analysis/            # AI-анализ
│   ├── sentiment.py          # метаданные постов
│   ├── comments_analysis.py  # метаданные комментариев
│   ├── hokimiyat_report.py   # ежедневный отчёт
│   └── focus_report.py       # фокус-отчёты (2 режима)
├── research/            # research через поисковики
│   ├── search_providers.py   # DuckDuckGo, Yandex
│   └── topic_research.py     # оркестратор search+ingest
├── delivery/            # доставка
│   ├── telegram_bot.py       # Bot API (legacy)
│   └── reporter.py           # форматирование + отправка с retry
├── storage/
│   └── database.py           # SQLite schema + queries
└── scheduler.py         # оркестрация пайплайнов
```

**Данные:** SQLite в `data/cpr_analytics.db`. Таблицы: `posts`, `comments`, `reporter_log`.

**Логи:** `data/update.log` (cron), stdout для ручных запусков.

---

## CLI-команды

```bash
python run.py collect              # сбор из всех источников
python run.py collect-rss          # только RSS
python run.py collect-web          # только web
python run.py collect-telegram     # только Telegram
python run.py telegram-auth        # авторизация Telethon

python run.py analyze              # AI-анализ новых постов
python run.py collect-comments     # сбор комментариев gazeta.uz
python run.py analyze-comments     # анализ комментариев

python run.py update               # /update скилл
python run.py monitor              # /monitor скилл
python run.py focus "тема" --mode detailed  # /focus скилл

python run.py stats                # статистика за сегодня
python run.py comments-stats       # статистика комментариев
python run.py posts [--negative]   # показать посты
```

---

## Стек

- Python 3.14
- Claude Haiku API — AI-анализ
- Crawl4AI 0.8 — headless web-скрейпинг
- Telethon 1.42 — MTProto для Telegram
- feedparser, BeautifulSoup4, httpx, PyYAML
- SQLite

---

## Приватность

Система работает полностью локально. API-ключи в `.env` (в gitignore). Telethon session — в `data/` (в gitignore). База SQLite — локальная.
