# Развёртывание CPR Media Analytics на сервере Amir AI

Этот архив — полный snapshot работающей CPR Media Analytics системы (Python 3.14 + Claude Haiku + Telethon + SQLite). На исходной машине (Шахруза) запускался через `python run.py X` команды + launchd cron каждые 4 часа.

**Цель:** запустить тот же стек на сервере Amir AI с минимальными изменениями.

---

## Что в архиве

```
cpr-media-analytics-export/
├── DEPLOY-AMIR-AI.md         ← ты сейчас читаешь
├── README.md                 — общее описание проекта
├── CLAUDE.md                 — описание для Claude Code
├── ARCHITECTURE.md           — архитектура data-pipeline
├── sources.md                — описание источников
├── config.yaml               — источники, каналы, reporter chat_id
├── requirements.txt          — Python зависимости
├── run.py                    — CLI entry point
├── .env                      — 5 ключей (ANTHROPIC, REPORTER_BOT_TOKEN, TELEGRAM_API_ID/HASH, DEEPGRAM)
├── .envrc                    — direnv (опционально)
├── .gitignore                — для будущего git init
├── src/                      — весь Python код (8 модулей)
│   ├── collectors/           — RSS, web, Telegram
│   ├── analysis/             — AI per-post + комментарии
│   ├── research/             — DuckDuckGo, Yandex
│   ├── delivery/             — Telegram доставка
│   ├── storage/              — SQLite layer
│   ├── bot/                  — Aziz Reporter standalone bot
│   ├── scheduler.py          — оркестрация
│   └── display.py            — pretty-print для CLI
├── scripts/                  — bash утилиты
└── data/
    ├── cpr_analytics.db      — рабочая БД (~32 MB, posts/comments/reporter_log/bot_conversations/bot_memory)
    └── telegram.session      — Telethon auth (~52 KB, БЕЗ него потребуется SMS-ре-auth)
```

**НЕ в архиве** (восстанавливаются на месте):
- `.venv/` — Python virtualenv (создаётся `python -m venv`)
- `__pycache__/` — Python bytecode cache
- `data/*.log` — старые логи (новые на месте)
- `data/cpr_analytics.db-shm` / `-wal` — SQLite WAL temp файлы
- `.git/` — git история (не нужна для развёртывания)

---

## Шаг 1 — распаковать

```bash
mkdir -p ~/cpr-media-analytics
cd ~/cpr-media-analytics
unzip /path/to/cpr-media-analytics-export.zip
```

(Или unzip на macOS finder двойным кликом + drag в нужное место.)

---

## Шаг 2 — проверить Python 3.14

```bash
python3 --version
# должно быть Python 3.14.x. Если нет:
brew install python@3.14
# или через uv/asdf
```

Проект тестировался на 3.14, может работать на 3.11+, но не гарантировано.

---

## Шаг 3 — virtualenv + зависимости

```bash
cd ~/cpr-media-analytics
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Если ошибки на `crawl4ai` — установи playwright браузеры отдельно:
```bash
playwright install chromium
```

---

## Шаг 4 — проверить ключи в .env

Открой `.env` и убедись что есть:
- `ANTHROPIC_API_KEY` — для Claude Haiku/Sonnet анализа
- `REPORTER_BOT_TOKEN` — токен @cpr_reporter_bot (Aziz Reporter)
- `TELEGRAM_API_ID` + `TELEGRAM_API_HASH` — Telethon API access (с https://my.telegram.org)
- `DEEPGRAM_API_KEY` — для voice transcription (если используется)

**Если ключи будут заменены на новые** (другой Anthropic/Telegram аккаунт) — поменяй значения и перезапусти приложение.

---

## Шаг 5 — Telethon session (КРИТИЧНО)

В архиве есть `data/telegram.session` — **уже авторизованная** сессия Telethon под номером Шахруза.

Два сценария:

### A) Использовать ту же Telegram-учётку (Шахруза)

Просто оставь `telegram.session` как есть. Возможны два issue при первом запуске:
- Telegram может попросить подтверждение «новый IP» — Шахрузу нужно будет подтвердить через приложение Telegram (нажать кнопку «Это я» в push-уведомлении)
- Если сессия отозвана (Telegram → Settings → Devices → Logout from sessions) — потребуется ре-auth

### B) Использовать другую Telegram-учётку (Amir/CPR)

Если хочешь чтобы Telethon работал под отдельным CPR-номером:
1. Удали `data/telegram.session`
2. Запусти первый раз `python run.py telegram-auth`
3. Введи новый номер телефона → подтверди код из SMS
4. Новая сессия сохранится в `data/telegram.session`

⚠️ TELEGRAM_API_ID и TELEGRAM_API_HASH в `.env` остаются те же (это application-level credentials с my.telegram.org, привязка к телефону отдельно).

---

## Шаг 6 — БД cpr_analytics.db

В архиве `data/cpr_analytics.db` (~32 MB). Содержит:
- Все собранные посты (posts table)
- Комментарии gazeta.uz (comments)
- Лог отправленных в Telegram-канал (reporter_log)
- Aziz bot conversations + memory (bot_conversations, bot_memory)

Можно использовать как есть (continue from snapshot) или начать с пустой:
```bash
mv data/cpr_analytics.db data/cpr_analytics.db.bak
python run.py init-db    # создаст пустую с нужной схемой
```

---

## Шаг 7 — Smoke test

```bash
# проверка БД
python run.py stats

# проверка collectors (один источник)
python run.py collect --source-name kun.uz

# проверка Aziz bot (запуск)
python run.py bot
# В отдельном терминале — напиши боту в Telegram, должен ответить
```

Если `python run.py bot` падает на «Telethon session unauthorized» — см. Шаг 5.

---

## Шаг 8 — cron / launchd

На исходной машине стояло launchd-задание каждые 4 часа на `python run.py update`. Чтобы повторить:

### macOS (launchd):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.cpr.update</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/<USER>/cpr-media-analytics/.venv/bin/python</string>
        <string>/Users/<USER>/cpr-media-analytics/run.py</string>
        <string>update</string>
    </array>
    <key>StartInterval</key>
    <integer>14400</integer>  <!-- 4 часа -->
    <key>WorkingDirectory</key>
    <string>/Users/<USER>/cpr-media-analytics</string>
    <key>StandardOutPath</key>
    <string>/Users/<USER>/cpr-media-analytics/data/launchd.out.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/<USER>/cpr-media-analytics/data/launchd.err.log</string>
    <key>RunAtLoad</key>
    <true/>
</dict>
</plist>
```
Сохранить как `~/Library/LaunchAgents/com.cpr.update.plist`, потом:
```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpr.update.plist
```

### Linux (cron):
```
0 */4 * * * cd /home/<user>/cpr-media-analytics && .venv/bin/python run.py update >> data/cron.log 2>&1
```

Аналогично для `monitor` (ежедневно) и других команд.

---

## Шаг 9 — Aziz Bot как сервис

`python run.py bot` — это long-running процесс (Telegram polling). На macOS используй launchd `KeepAlive=true`, на Linux — systemd unit или supervisor.

Пример для launchd (KeepAlive вместо StartInterval):
```xml
<key>KeepAlive</key>
<true/>
<key>ProgramArguments</key>
<array>
    <string>/path/to/.venv/bin/python</string>
    <string>/path/to/run.py</string>
    <string>bot</string>
</array>
```

---

## Roadmap: миграция в NanoClaw skills

Сейчас это **standalone Python проект**. План на следующую итерацию (когда стабилизируется на новом сервере):

1. Создать NanoClaw agent_group `telegram_cpr` в Amir AI installation
2. Переписать на skills:
   - `cpr-collector` (вызывает src/collectors/* через subprocess или через rewrite в TS)
   - `cpr-analyzer` (Claude Haiku через OneCLI vault)
   - `cpr-focus`, `cpr-monitor`
   - `aziz-bot-handler` (заменит standalone bot на NanoClaw agent с Telegram channel adapter)
3. БД cpr_analytics.db → persistent mount в `groups/telegram_cpr/data/`
4. Telethon session → persistent volume
5. Scheduled tasks через NanoClaw cron вместо launchd

Это даст:
- Единая инфра управления (через Amir admin)
- Per-agent billing tracking
- Унифицированные logs / observability
- Централизованный vault для ключей

ETA refactor: 1-2 дня после стабилизации Amir AI.

---

## Проблемы & support

При проблемах — звонок Шахрузу (он автор оригинальной системы). Логи `data/*.log` + `data/launchd.err.log` дают полную картину.

Контакт: [@shakhruz_ashirov](https://t.me/shakhruz_ashirov)
