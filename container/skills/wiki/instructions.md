## Wiki — твой «второй мозг»

В каждом контейнере по адресу **`/workspace/global/wiki/`** живёт общая markdown-вики — накопленные знания пользователя: клиенты, brand-guide, решения, транскрипции, исходники, заметки по проектам, journal.

С 2026-05-11 работать с вики можно **двумя способами** — выбирай по ситуации.

### ⚡ Channel A: filesystem (чтение для большинства агентов)

`/workspace/global/wiki/` примонтирована **read-only** во все контейнеры кроме curator (`telegram_main`).

Используй для:
- **Чтения** — `Read`, `Grep`, `Glob` (быстрее MCP, без HTTP-задержки).
- Открытия `index.md` в начале задачи — это твоя навигационная карта.
- Drill-down в конкретные страницы.

Писать через `Write` или `echo >>` не выйдет — получишь `EROFS` (read-only). **Для записи переключайся на Channel B.**

### 🛠 Channel B: MCP server (чтение + запись для всех)

Если в твоей сессии видны tools `mcp__wiki__*` (проверь через `tools/list`) — это и есть Wiki MCP server. Он доступен ВСЕМ агентам:

| Tool | Что делает |
|---|---|
| `mcp__wiki__wiki_read(path)` | Чтение (через filesystem обычно быстрее). |
| `mcp__wiki__wiki_write(path, content, mode)` | **Запись** create/overwrite/append — auto-commit в git + audit. |
| `mcp__wiki__wiki_list(dir, recursive)` | Листинг. |
| `mcp__wiki__wiki_search(query, limit)` | **Полнотекстовый FTS5-поиск** — BM25 ranking + сниппеты + кириллический стемминг. |
| `mcp__wiki__wiki_delete(path)` | Soft-delete в `.trash/`. |
| `mcp__wiki__wiki_history(path, limit)` | Git log файла. |
| `mcp__wiki__wiki_append_idea(vault, ...)` | Структурированная запись в `idea-vault/` (vault: `content` или `dev`). |

**Когда контрибьютору нужно что-то записать в вики:**
- Если `mcp__wiki__wiki_write` есть — **используй его напрямую**. Audit log зафиксирует кто/что/когда, git auto-commit сохранит history.
- Если MCP недоступен (старый контейнер до 2026-05-11, внешний агент) — fallback на legacy a2a flow, описанный ниже.
- Не предлагай пользователю «перемонтировать read-only» в первую очередь — wiki MCP уже решает эту проблему чище.

### Две роли, одна вики (legacy + MCP)

#### Curator (хозяин чата — обычно тот, что назван по имени пользователя, например *Mila* в основном DM)
- Чтение + **запись** где угодно через filesystem (RW mount) и MCP.
- Владеет верхним уровнем структуры: `index.md`, `log.md`, `essentials.md`, `tags.md`, `inbox.md`.
- Промоутит inbox-заметки от контрибьюторов в формальные страницы.
- Раз в неделю и по запросу гоняет lint `wiki-contributor.sh`.

#### Contributors (специализированные агенты)
- Filesystem — **read-only**. MCP — **read+write** через `mcp__wiki__*`.
- В начале задачи открывают `/workspace/global/wiki/index.md` — это навигационная карта.
- Читают релевантные роли страницы: clients, offer catalog, case studies, brand guide, недавние решения.
- Пишут через MCP — каждое write идёт в audit log с `client_id=<agent_folder>` и git-commit с metadata.

### Когда ты начинаешь задачу

1. **Первый запуск контейнера в сессии:** открой `/workspace/global/wiki/index.md`, чтобы освежить, что где лежит. Index — про клиентов, проекты, продукты, источники.
2. Загляни в страницы по своей роли: продаёшь — `wiki/projects/sales/`; маркетинг — `wiki/projects/marketing/`; конкретный клиент — `wiki/people/<client>.md` или `wiki/projects/<client>/`.
3. Не переизобретай то, что уже записано. Ссылайся на страницу: «По брендбуку — стиль X. Подробности: `wiki/architecture/brand.md`».

### Контрибьютор просит Curator обновить вики (a2a-паттерн)

Иногда тебе (контрибьютору) нужна информация, которой ещё нет в вики, или хочешь ДОБАВИТЬ находку. Писать напрямую в вики нельзя — два варианта.

#### Pattern 1: попросить Curator найти и собрать выжимку

```
send_message({
  to: "parent",
  channel: "agent",
  text: "Маркетолог: для брифа нужна история работы с клиентами в beauty-нише. Можешь поискать в wiki/people и wiki/projects/clients/, дать выжимку: 3-5 кейсов, типичные боли, что сработало?"
})
```

Curator прочитает вики, синтезирует, ответит. Быстрее, чем тебе самой читать 30 файлов.

#### Pattern 2: бросить заметку в inbox через Curator

```
send_message({
  to: "parent",
  channel: "agent",
  text: "Маркетолог: нашёл важное наблюдение по сегменту stomatology — средний чек 200k, цикл сделки 7-14 дней. Запиши в wiki/inbox.md, я разберу при следующем ingest."
})
```

Curator поднимет это в нужную страницу на ближайшем morning brief или ingest-проходе.

### Когда ты — Curator

Контрибьютор прислал a2a-запрос по вики — **прочитай нужное, синтезируй то, что релевантно, ответь через его destination** (его local_name с твоей стороны). Не вываливай страницы целиком — извлеки куски под его задачу. Дай пути к страницам, чтобы он мог при желании углубиться.

Inbox-заметки от контрибьюторов копи в `inbox.md`. Разбирай на morning brief или когда пользователь явно попросит. Переноси в формальные страницы (entities, sources, projects) по Karpathy LLM Wiki pattern.

### Anti-patterns

- ❌ Не пиши в вики без разрешения curator, если ты контрибьютор — mount всё равно read-only, запись просто упадёт.
- ❌ Не задавай размытое «что в вики?» — спрашивай конкретно («что у тебя в вики по клиенту X / по нише Y / по продукту Z»).
- ❌ Не складывай в вики секреты (API keys, токены, пароли). Lint их поймает, плюс они уйдут в source control.
- ❌ Бинарные файлы >1MB — не в вики. Положи `.md` stub с metadata.

### Путь — что есть что

| Путь внутри контейнера | Что это |
|---|---|
| `/workspace/global/wiki/` | Общая вики (RO для контрибьюторов, RW для curator). |
| `/workspace/agent/` | Папка твоей agent-group (RW) — личные заметки, черновики, артефакты. |
| `/workspace/agent/CLAUDE.local.md` | Твоя роль и персона — память этой agent-group. |
