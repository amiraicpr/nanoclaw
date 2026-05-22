# 03 — Step by step

This is the install walkthrough. Each step lists the template(s) it uses and the reference commit you can `git show` for the canonical Mila version.

The numbering matches the order Mila stabilised the fixes; you can deviate if you have a reason, but the order minimises broken-half-state windows.

> Before you start: pick your migration numbers and renumber `templates/migration-016-telegram-topics.ts.template` and `templates/migration-017-dm-shared-session.ts.template` accordingly. Update the file names, the exported `migration0XX` symbol, and the `version` field. Then wire them into `src/db/migrations/index.ts` alongside the existing entries.

## Step 1 — Add `telegram_topics` table

**Template:** `templates/migration-016-telegram-topics.ts.template`
**Reference:** commit `099220c` and CRUD helpers in `78c110c`.

Copy the migration. Add a sibling `src/db/telegram-topics.ts` with the CRUD helpers (`getTopicName`, `upsertTopic`, `listSupergroupChatIds`) — the template comments at the top of the migration document the schema, and the structure of the helper is mechanical. Mila keeps both files at:

- `src/db/migrations/016-telegram-topics.ts`
- `src/db/telegram-topics.ts`

Run `pnpm run build` to make sure the migration registers.

## Step 2 — Collapse DM wirings to `shared`

**Template:** `templates/migration-017-dm-shared-session.ts.template`
**Reference:** see the file at `src/db/migrations/017-dm-shared-session.ts` in Mila.

This is a one-shot, idempotent SQL flip. Run it once and it touches only the wirings that are still `per-thread` for `is_group=0`. If you have never seen the per-thread DM bug, the migration is a no-op — leave it in anyway, it documents the invariant.

## Step 3 — Patch `container-runner-v3.ts spawnGroupContainer`

**Template:** `templates/session-routing-population.ts.snippet` (snippet for the v3 spawn path)
**Reference:** commit `42336ac`.

Inside `spawnGroupContainer`, just before the container actually starts, iterate every active session of the agent group and call `writeSessionRouting(agentGroup.id, session.id)` plus, if you have `agent_destinations`, `writeDestinations(agentGroup.id, session.id)`. Both writers are idempotent; the no-op cost on the happy path is negligible.

## Step 4 — Patch `session-manager.ts resolveSession`

**Reference:** commit `b2e4e5a`.

Right after `initSessionFolder(...)` and the `log.info('Session created', ...)` line, add a `try { writeSessionRouting(agentGroupId, id); } catch (err) { log.warn(...) }` block. This makes sure a session born while the v3 container is already running has a routing row from t=0, not from the next spawn.

## Step 5 — Patch `multi-session-poll-loop.ts` to write the marker

**Template:** `templates/current-session-marker-write.ts.snippet`
**Reference:** commit `7459d01`.

At the top of `processSessionBatch(sessionId, …)`, immediately after `touchHeartbeat(sessionId)`, write the atomic marker:

```ts
const marker = '/workspace/.current-session';
const tmp = `${marker}.tmp`;
fs.writeFileSync(tmp, sessionId);
fs.renameSync(tmp, marker);
```

Also set `process.env.NANOCLAW_CURRENT_SESSION_ID = sessionId` for in-process code paths (the parent agent-runner side; the MCP subprocess will read the file, not env).

## Step 6 — Patch `db/connection.ts` with the new primitives

**Template:** `templates/openSessionDbs-primitive.ts.snippet`
**Reference:** commits `d6b6967` (re-resolve) and `3dd6757` (`readCurrentSessionIdRequired` + `openSessionDbs`).

Two additions in `container/agent-runner/src/db/connection.ts`:

1. Make `resolveInboundPath()` and the matching outbound path read `/workspace/.current-session` first, fall back to the alphabetic-first session only when the marker is not yet present. Add a `maybeRotate()` that closes and clears the cached handles when the marker changes.
2. Export `readCurrentSessionIdRequired()` (throws on missing marker) and `openSessionDbs(sessionId)` (opens fresh, uncached handles; caller closes them).

## Step 7 — Refactor every MCP tool to use the new primitives

**Template:** `templates/openSessionDbs-primitive.ts.snippet` (shows the call pattern)
**Reference:** commits `53c2de4` (core.ts), `5635a0c` (multi-mila.ts), `ac3f86d` (scheduling.ts), `fce8c1a` (self-mod.ts), `f3b10ac` (interactive.ts), `8fa93f5` (helper twins).

For each MCP tool handler in `container/agent-runner/src/mcp-tools/*.ts`:

```ts
async function send_message(args: …) {
  const sessionId = readCurrentSessionIdRequired();
  const { inbound, outbound, close } = openSessionDbs(sessionId);
  try {
    // ... use inbound, outbound (passed explicitly into any helper)
  } finally {
    close();
  }
}
```

The point is: no MCP tool should call the module-level `getInboundDb()` / `getOutboundDb()` singletons. Pass explicit handles to every helper. Audit by grep: `rg "getInboundDb\(\)|getOutboundDb\(\)" container/agent-runner/src/mcp-tools/` should be empty after this pass.

## Step 8 — Add the per-turn `<session_context>` header

**Template:** `templates/context-prompt-injection.ts.snippet`
**Reference:** commit `7459d01`, extended in `0e6bfcf` to include `topic_name`.

In `processSessionBatch`, after you build `prompt = formatMessages(...)`, also build a `buildSessionContextHeader(sessionId, routing)` block and prepend it to `config.systemContext.instructions` for THIS turn only:

```ts
const header = buildSessionContextHeader(sessionId, routing);
const perTurnSystemContext = {
  ...(config.systemContext ?? {}),
  instructions: header + (config.systemContext?.instructions ?? ''),
};
```

The header shape is documented in the snippet. The `topic_name` field requires steps 9 and 10 — wire it as `null` for now if you have not yet populated `telegram_topics`.

## Step 9 — Copy the topic-fetch scripts

**Templates:**
- `templates/fetch-telegram-topics.ts.template`
- `templates/_fetch-topics.py.template`

**References:** commits `ad8bb62`, `612ceb7`, `0e6bfcf`.

Two files:

- `scripts/fetch-telegram-topics.ts` — Node-side driver. Lists supergroup chat ids from `messaging_groups`, spawns the Python helper, upserts results.
- `scripts/_fetch-topics.py` — Python helper. Reuses the `telegram-scanner` userbot session by copying it to a tmp file (Telethon's SQLite session library does not tolerate two concurrent clients on the same file).

Edit the hardcoded paths at the top of `_fetch-topics.py` (`SCANNER_DIR`, `pythonBin` in the TS driver). Run once by hand:

```bash
NODE_OPTIONS="" pnpm exec tsx scripts/fetch-telegram-topics.ts
```

You should see `Done. Upserted N topic row(s).` Verify with `sqlite3 data/v2.db "SELECT * FROM telegram_topics LIMIT 10;"`.

## Step 10 — Schedule the daily topic refresh

**Template:** `templates/com.nanoclaw.fetch-telegram-topics.plist.template`

Replace `__INSTALL_ROOT__` with your install path. Drop into `~/Library/LaunchAgents/` and `launchctl load` it. The default runs at 04:30 local — pick a quiet hour. Linux: convert to a systemd timer with the same cadence.

## Step 11 — Patch `host-sweep.ts sweepSession`

**Reference:** commit `18b53cb`.

Inside `sweepSession(session)`, after reading `agentGroup`, decide whether you are in v3:

```ts
const isV3 = (agentGroup.container_model ?? '').toLowerCase() === 'group';
let isContainerAliveForSession: () => boolean;
if (isV3) {
  const { isGroupContainerRunning } = await import('./container-runner-v3.js');
  isContainerAliveForSession = () => isGroupContainerRunning(agentGroup.id);
} else {
  isContainerAliveForSession = () => isContainerRunning(session.id);
}
```

Replace every subsequent `isContainerRunning(session.id)` call inside `sweepSession` with `isContainerAliveForSession()`. Skip the 4.5 per-session idle-kill block entirely when `isV3` — v3 has its own group-level idle-kill in `sweepV3GroupIdleKill`.

## Step 12 — Patch the chat-sdk-bridge with the hard-fail guard

**Reference:** commit `338c69f`.

In `src/channels/chat-sdk-bridge.ts`, inside the adapter's `deliver(platformId, threadId, message)` function, immediately before the `const tid = threadId ?? platformId` line:

```ts
if (threadId === null && platformId.startsWith('telegram:-100')) {
  const err = new Error(
    `Refusing to deliver Telegram supergroup message with null thread_id (platformId=${platformId}). ` +
      `This is a routing bug — see container/agent-runner/src/db/connection.ts for the v3 session marker.`,
  );
  log.error(err.message, { platformId, threadId });
  throw err;
}
```

This will surface any future regression of the routing bug as a thrown error in delivery instead of a silent General-routing.

## Step 13 — Install the voice / document bridge

**Templates:**
- `templates/voice-bridge.py.template`
- `templates/voice-bridge-config.py.template`
- `templates/tenant.toml.example`

The bridge is multi-tenant — one Telethon session serves any number of NanoClaw installs on the same host. There is no source patch per install; each install just drops a TOML file into `telegram-scanner/tenants/`.

### 13a — Copy the source files

```
voice-bridge.py.template          → telegram-scanner/voice_bridge.py
voice-bridge-config.py.template   → telegram-scanner/voice_bridge_config.py
```

Both are install-agnostic. No `MILA_SUPERGROUPS`, `MILA_BOT_USER_ID`, or webhook URL constants to edit.

### 13b — Register your install

Copy `templates/tenant.toml.example` to `telegram-scanner/tenants/<your-install>.toml`, e.g. `tenants/milena.toml`, and fill in:

- `name` — short identifier (used in log lines)
- `db_path` — absolute path to your install's `data/v2.db`
- `env_path` — absolute path to your install's `.env` (for `DEEPGRAM_API_KEY` fallback)
- `webhook_url` — your nanoclaw host webhook (Mila: `http://localhost:3000/webhook/telegram`)
- `cache_dir` — host-side cache for document downloads. Must match the mount point of `/workspace/global/wiki/cache/document-bridge` inside your agent containers
- `bot_user_id` — your bot's numeric user_id

Leave `auto_discover = true` and the bridge will read your `messaging_groups` table for supergroup chat_ids on startup and every 15 min thereafter.

### 13c — Wire into the scanner

Import and call `voice_bridge.register_bridge(client)` after `await client.start()` in `telegram-scanner/server.py`. The Mila reference is the `_http_main_with_voice_bridge()` coroutine.

### 13d — Restart and verify

```bash
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
tail -F telegram-scanner/data/server.err.log
```

Expected log lines on boot:

```
Loaded tenant: <your-install>
Auto-discovered N supergroups for <your-install>
Voice + document bridge wired: tenants=[<your-install>] chats=N
```

If `N` is 0, jump to `installation/04-troubleshooting.md` → "No supergroups detected for tenant".

## Step 14 — Add the supervisor MCP tools

**Template:** `templates/supervisor-mcp-tool.ts.snippet`

Drop the snippet into `container/agent-runner/src/mcp-tools/supervisor.ts` and register it in `mcp-tools/index.ts`. Tools provided: `read_topic_activity`, `inject_topic_message`, `list_forum_topics`. They work only in v3 (sessions visible at `/workspace/sessions/<sess>/`).

## Step 15 — Build, restart, verify

```bash
pnpm run build
pnpm exec tsc -p container/agent-runner/tsconfig.json --noEmit
./container/build.sh
launchctl kickstart -k gui/$(id -u)/com.nanoclaw
```

Verify checklist:

1. Tail `logs/nanoclaw.log` while you post a text message in topic "Books".
2. Look for: `Session created … threadId=telegram:-…:178`, then a container spawn, then an outbound delivered with the same thread_id back to topic 178.
3. Send a voice message in the same topic. Look in `telegram-scanner/logs/*.log` for `voice-bridge` lines and a POST to your webhook. The agent should reply in topic 178, not General.
4. From the General topic, have the agent call `read_topic_activity('telegram:-…:178', 5)` — it should return the last 5 messages from the Books session.

## Step 16 — Per-supergroup CLAUDE.local.md

Each agent group needs to know how to route its own role by `thread_id`. See `examples/supergroup-CLAUDE.local.md.example` for the pattern Mila uses. Two ideas worth borrowing:

- A "🚫 General topic — do not write autonomously" rule for the supervisor session, so the General agent doesn't speak up unprompted in a busy chat.
- A `thread_id → role` table the agent consults at turn start, so the same agent group can carry several distinct behaviours.
