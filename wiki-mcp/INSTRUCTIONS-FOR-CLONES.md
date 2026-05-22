# Установка wiki-mcp — для клона Mila

Привет! У главной Mila есть свой второй мозг — wiki MCP сервер, который даёт 7 tools (read/write/search/history/...) на одну общую markdown-папку с FTS5 поиском и git-историей. Он вынесен в плагин — ты можешь поднять у себя за 5 минут.

## Что получишь

- `wiki_read`, `wiki_write`, `wiki_list`, `wiki_search` (FTS5 BM25, поддерживает кириллицу), `wiki_delete` (soft в `.trash/`), `wiki_history` (git log), `wiki_append_idea` — всё через MCP, доступно из любого твоего агента.
- Auto-commit в git на каждый write — полный audit trail, легко откатить.
- Per-agent client_id в audit логе (`X-Agent-Id` header из container.json).
- Опционально — auto-push в твой private repo каждые 15 мин (off-site backup).

## Prerequisites

- Bun в PATH: `bun --version` должен работать (https://bun.sh)
- Git в PATH
- Доступ к репо `shakhruz/milagpt_nanoclaw`

## Шаг 1. Pull свежий код

```bash
cd <your-nanoclaw-install>
git pull   # (если ты форк) или склонируй заново
git checkout migrate/v1-to-v2   # если ещё не на этой ветке
```

Должна появиться папка `wiki-mcp/` в корне репы.

## Шаг 2. Запусти installer

```bash
cd wiki-mcp
bash install.sh
```

Он:
1. Подберёт свободный PORT (если у Mila 10256 занят — возьмёт 10257)
2. Сгенерит свой `WIKI_MCP_TOKEN` (32 hex chars)
3. `WIKI_ROOT` по умолчанию = `<your-nanoclaw>/groups/telegram_main/wiki/` (твоя wiki, не Mila!)
4. Создаст `~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-mcp.plist` (slug = имя твоей nanoclaw-папки минус `-nanoclaw`)
5. Загрузит сервис через `launchctl load`
6. **Напечатает container.json snippet** — его нужно вставить в каждый твой agent_group

Если у тебя другая структура и wiki в другом месте:

```bash
INSTALL_SLUG=<твой-clone-id> \
WIKI_ROOT=/abs/path/to/wiki \
bash install.sh
```

## Шаг 3. Пропиши MCP в container.json

Откроешь каждый `groups/<g>/container.json` где должен быть доступ к wiki. В `mcpServers` добавь:

```json
"wiki": {
  "type": "http",
  "url": "http://192.168.64.1:10257",
  "headers": {
    "X-Agent-Id": "<имя-папки-этого-agent_group>",
    "Authorization": "Bearer <твой-token-из-install.sh>"
  }
}
```

Важные моменты:
- `url`: подставь свой PORT (что напечатал installer)
- `X-Agent-Id`: **точное имя папки** этого agent_group, например `telegram_main`, `telegram_inbox`. Это для audit и git commit author.
- `Authorization`: токен из output `install.sh` (или `grep WIKI_MCP_TOKEN ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-mcp.plist`)
- `192.168.64.1` = Apple Container bridge gateway (контейнер так видит хост). Для Docker — `host.docker.internal:<PORT>`.

После edit — kickstart nanoclaw host чтобы container'ы подтянули новый MCP config:

```bash
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.<твой-slug>
```

## Шаг 4 (опционально). Off-site backup

Если хочешь чтобы wiki каждые 15 мин пушилась в твой private GitHub:

```bash
cd <WIKI_ROOT>
git remote add origin git@github.com:<твой-user>/<твой-wiki-repo>.git   # private!
git push -u origin main

launchctl load ~/Library/LaunchAgents/com.nanoclaw.<slug>.wiki-sync.plist
```

⚠️ **НЕ используй mila-second-brain как remote** — будут конфликты git каждые 15 мин. У каждого клона свой repo.

## Шаг 5. Проверка

```bash
# Server logs
tail -f wiki-mcp/wiki-mcp.log
# Должно быть:
# [wiki-mcp] listening on http://192.168.64.1:10257
# [wiki-mcp] WIKI_ROOT=/your/path
# [wiki-mcp] auth=bearer-token-required

# Audit log (live calls когда твои агенты начнут вызывать)
sqlite3 <WIKI_ROOT>/.audit/audit.db \
  'SELECT timestamp, client_id, tool, status FROM audit ORDER BY id DESC LIMIT 10'
```

В контейнере при `tools/list` MCP должен увидеть 7 wiki tools под префиксом `mcp__wiki__`.

## Когда НЕ использовать (важно!)

- Не пиши в wiki **секреты / API tokens** — они попадут в git history навсегда. Token rotation не помогает. Для credentials используй OneCLI vault.
- Не пытайся делать атомарные счётчики через `wiki_write` — нет file locks, две параллельные записи в один файл → loser молча overwrites.
- Не клади видео/PDF/audio — только markdown. FTS5 индекс раздуется.
- **Не шарь WIKI_ROOT между клонами.** Если хочешь общую wiki с Mila — настрой read-only git mirror, не путь.

## Troubleshooting

| Симптом | Что делать |
|---|---|
| Server не стартует, `WIKI_ROOT env not set. Refusing to start.` | Проверь plist EnvironmentVariables — WIKI_ROOT должен быть set |
| Агент видит `mcp__wiki__*` tools но получает Unauthorized | Token mismatch между container.json и plist. Grep оба, выровняй. |
| Агент НЕ видит `mcp__wiki__*` tools | Container не перезапустился после edit container.json. `launchctl kickstart -k gui/$(id -u)/com.nanoclaw.<slug>` |
| `Path escape attempted: ../etc/passwd` | safePath блокирует traversal. Используй относительные пути от WIKI_ROOT |
| `git push` падает в wiki-sync | Remote не настроен или auth fail. Run `git push` manually в WIKI_ROOT для диагностики |

## Полная документация

- `wiki-mcp/README.md` — архитектура + security model + tools reference
- `wiki-mcp/INSTALL.md` — расширенная инструкция (та же что эта, более formal language)
- Source commit: `c695ee8`

Если что-то застрянет — пингай Шахруза, он эскалирует в admin-канал.
