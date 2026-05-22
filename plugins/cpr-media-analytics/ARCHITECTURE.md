# CPR Analytics — Архитектура мониторинга

## Общая схема

```
Источники → Сборщики → Хранилище → Анализ → Доставка (Telegram)
```

## 1. Сборщики данных (Collectors)

### 1.1. RSS-сборщик
- **Источники:** kun.uz, podrobno.uz (и другие с RSS)
- **Технология:** Python + `feedparser`
- **Частота:** каждые 15 минут
- **Плюсы:** легковесный, не блокируется, структурированные данные

### 1.2. Web-скрейпер
- **Источники:** daryo.uz, gazeta.uz, qalampir.uz
- **Технология:** Python + `httpx` + `BeautifulSoup4`
- **Частота:** каждые 30 минут
- **Стратегия:** парсинг главной страницы → извлечение новых статей → парсинг полного текста
- **Для заблокированных сайтов (anhor.uz, troll.uz):** использовать `playwright` с headless-браузером

### 1.3. Telegram-мониторинг
- **Источники:** все Telegram-каналы и чаты из списка
- **Технология:** `Telethon` (Telegram MTProto API через user account)
- **Почему Telethon, а не Bot API:**
  - Bot API не может читать каналы, в которых бот не администратор
  - Telethon позволяет подписаться на публичные каналы и читать сообщения в реальном времени
  - Можно получать историю сообщений
- **Альтернатива:** `Pyrogram` (аналогичный функционал)
- **Частота:** real-time (event-based) + polling каждые 5 минут для надёжности

### 1.4. Мониторинг соцсетей (фаза 2)
- Twitter/X: `tweepy` или Nitter-скрейпинг
- Instagram: неофициальные API-обёртки
- YouTube: YouTube Data API v3

## 2. Хранилище

### SQLite (для начала) → PostgreSQL (при масштабировании)

```sql
-- Основная таблица публикаций
CREATE TABLE posts (
    id INTEGER PRIMARY KEY,
    source_type TEXT,        -- 'rss', 'web', 'telegram', 'twitter'
    source_name TEXT,        -- 'kun.uz', '@makarenko_channel'
    external_id TEXT UNIQUE, -- для дедупликации
    title TEXT,
    content TEXT,
    url TEXT,
    published_at DATETIME,
    collected_at DATETIME,
    language TEXT,            -- 'ru', 'uz', 'en'
    sentiment_score REAL,    -- от -1.0 до 1.0
    topics TEXT,             -- JSON-массив тем
    is_negative BOOLEAN,
    is_reported BOOLEAN DEFAULT FALSE
);
```

## 3. Анализ

### 3.1. Определение языка
- `langdetect` или `fasttext` для автоматического определения UZ/RU/EN

### 3.2. Анализ тональности (sentiment)
- **Вариант A:** Claude API — лучшее качество для русского/узбекского
- **Вариант B:** Локальные модели для быстрого первичного фильтра

### 3.3. Тематическая классификация
- Ключевые слова + Claude API для точной категоризации
- Настраиваемые фильтры по темам

## 4. Доставка

### Telegram-бот для отчётов
- Real-time алерты: негативные публикации, целевые темы
- Ежедневный дайджест: утром в 9:00
- Форматирование: заголовок + краткое содержание + ссылка + тональность

## 5. Структура кода

```
projects/cpr-analytics/
├── README.md
├── sources.md
├── ARCHITECTURE.md
├── requirements.txt
├── config.yaml              # настройки источников и фильтров
├── src/
│   ├── __init__.py
│   ├── collectors/
│   │   ├── __init__.py
│   │   ├── rss_collector.py
│   │   ├── web_scraper.py
│   │   └── telegram_collector.py
│   ├── storage/
│   │   ├── __init__.py
│   │   └── database.py
│   ├── analysis/
│   │   ├── __init__.py
│   │   ├── sentiment.py
│   │   └── topics.py
│   ├── delivery/
│   │   ├── __init__.py
│   │   └── telegram_bot.py
│   └── scheduler.py         # оркестрация задач
└── data/
    └── cpr_analytics.db     # SQLite база
```

## 6. План реализации

### Фаза 1 (MVP)
1. RSS-сборщик для kun.uz и podrobno.uz
2. SQLite-хранилище
3. Базовый анализ тональности через Claude API
4. Отправка алертов в Telegram

### Фаза 2
5. Web-скрейпер для остальных сайтов
6. Telegram-мониторинг каналов через Telethon
7. Расширенная фильтрация и темы

### Фаза 3
8. Мониторинг соцсетей
9. Ежедневные аналитические отчёты
10. Дашборд (опционально)
