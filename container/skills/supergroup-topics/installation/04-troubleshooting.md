# 04 — Troubleshooting

Bugs we hit during stabilisation, written so you can pattern-match. If you see X, the cause is Y, the fix is Z.

## "All topic messages end up in General"

**Cause.** The MCP stdio subprocess pinned its `getInboundDb()` / `getOutboundDb()` handles at boot to the alphabetically-first session — which is always General. Every `send_message`, `add_reaction`, `edit_message` from any topic-session wrote to General's `outbound.db` with General's `thread_id`.

**Fix.** Pieces 3, 4, 5 of the skill. The marker file `/workspace/.current-session` is the source of truth; both the singleton getters and every MCP tool must read it on each call.

**Verify.** With multiple v3 sessions active, run `lsof -p <mcp-subprocess-pid> | grep outbound.db`. Path should change as messages cycle through different topics.

## "The agent thinks it's in General no matter which topic the message came from"

**Cause.** `session_routing` row is empty, OR the formatter strips `thread_id` from per-message XML (it does — by design), so the agent has no signal about which topic the current turn is from.

**Fix.** Pieces 2 (populate `session_routing` on spawn AND on session creation) and 6 (per-turn `<session_context>` header prepended to system prompt).

**Verify.** Check `data/v2-sessions/ag_…/sessions/sess-…/inbound.db`:

```bash
sqlite3 inbound.db "SELECT * FROM session_routing;"
```

You should see a row with `channel_type='telegram'`, `platform_id='telegram:-100…'`, `thread_id='telegram:-100…:178'`. If empty, run the backfill: `pnpm exec tsx scripts/backfill-routing-v3.ts`.

## "No supergroups detected for tenant" / "Auto-discovered 0 supergroups"

**Cause.** The bridge's tenant config loader queried your install's `db_path` but found no matching rows. Either the path is wrong, the install hasn't run migrations yet, or your supergroups aren't tagged as `is_group=1`.

**Fix.**

1. Verify `tenants/<your-install>.toml` `db_path` points at the right file:
   ```bash
   ls -l /path/from/tenant.toml/db_path
   ```
2. Sanity-check the install's DB has the expected rows:
   ```bash
   sqlite3 /path/to/v2.db "SELECT platform_id, is_group FROM messaging_groups WHERE platform_id LIKE 'telegram:-100%';"
   ```
   Every supergroup you want bridged must have `is_group=1`.
3. If the rows aren't there yet, either add them via `/manage-channels` or seed the `chat_ids` list explicitly in the TOML — both lists are union'd.
4. After fixing, either wait up to 15 min for the next refresh or restart the scanner:
   ```bash
   launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
   ```

**Verify.** Log line `Auto-discovered N supergroups for <your-install>` shows the expected N.

## "Voice messages in a forum supergroup never reach the agent"

**Cause.** Bot API limitation. Even when your bot has `can_read_all_group_messages: true`, voice and most media in forum-mode supergroups are not pushed to bots. Text and `@bot_mention` work; voice does not.

**Fix.** Install the `voice_bridge.py` Telethon userbot from piece 10. The bridge listens to NewMessage in your supergroups, transcribes voice via Deepgram, and POSTs a synthetic Bot API update to the nanoclaw webhook.

**Verify.** Tail `telegram-scanner/logs/*.log` while you send a voice. Expected lines:

```
voice-bridge: voice in chat=-1003766101438 thread=178 from=12345 dur=14
voice-bridge: deepgram transcript len=87
voice-bridge: posted synthetic update, webhook status=200
```

Then the agent sees the message via the normal text path.

## "send_file files are delivered but go to the wrong topic"

**Cause.** Same singleton-DB bug as the "everything in General" one above, but specifically surfaces when the tool computes an outbox path. The outbox path is built off `outbound.db`'s session id, which used to be General's.

**Fix.** Already covered by piece 5 — every MCP tool, including the `send_file` resolver, reads `readCurrentSessionIdRequired()` and opens session-scoped DBs.

**Verify.** Send a file from a topic agent. Inspect `data/v2-sessions/ag_…/sessions/<expected-session>/outbox/` — the file should land in that session's outbox, not General's.

## "After migrating to v3 the agent replies in the wrong branch"

**Cause.** v3's `spawnGroupContainer` originally skipped the `writeSessionRouting + writeDestinations` calls that v2 did per spawn. Sessions born under v3 had empty `session_routing` and empty `agent_destinations`, so the agent didn't know which channel + thread to talk back to and defaulted to whatever it found first.

**Fix.** Piece 2. Make `spawnGroupContainer` iterate sessions of the agent group and populate both tables before booting the container. Also patch `resolveSession` to write routing on session creation.

**Verify.** For any active session: `SELECT * FROM session_routing` in its `inbound.db` should not be empty, and the row's `thread_id` should match the supergroup topic the user spoke in.

## "60s after a long turn, the sweep resets messages_in.status='pending' under a running container"

**Cause.** `sweepSession` used `isContainerRunning(session.id)`, which checks the v2 per-session container map. v3 containers are tracked per agent_group, not per session, so the check always returned `false` and sweep decided the container had crashed.

**Fix.** Piece 9. Dispatch on `agentGroup.container_model` and call `isGroupContainerRunning(agentGroup.id)` for v3.

**Verify.** Grep `logs/nanoclaw.log` for `Crashed-container cleanup` lines after a long turn — should be empty for v3 sessions.

## "Topic name shows as raw numeric thread_id"

**Cause.** `telegram_topics` not populated, or the daily refresh cron isn't running.

**Fix.** Piece 7 + step 9 + step 10. Run `pnpm exec tsx scripts/fetch-telegram-topics.ts` manually. Check that the launchd plist is loaded: `launchctl list | grep fetch-telegram-topics`. Look at `logs/fetch-telegram-topics.err.log` for clues.

Common gotchas in the Python helper:

- "too many values to unpack (expected 5)" — system Python's Telethon is older than the userbot session schema. Pin to the venv's Python (`/opt/telegram-scanner/.venv/bin/python3.12` or wherever yours lives).
- Empty session file lock — Telethon won't open the same SQLite session twice. The helper copies the session to a tmp file; make sure the copy is fresh on each run.

## "Delivery throws `Refusing to deliver Telegram supergroup message with null thread_id`"

**Cause.** A regression of the routing bug — something wrote an outbound row without a thread_id. The hard-fail guard from piece 8 is doing exactly what it's supposed to: surfacing the bug instead of silently routing to General.

**Fix.** Find the outbound write that skipped thread_id. Most likely a new MCP tool that wasn't refactored in piece 5. Audit:

```bash
rg "messages_out" container/agent-runner/src/ -l
```

Any handler that writes `messages_out` must compute `thread_id` from the session's routing, not pass `null`.

**Workaround (temporary).** Comment out the guard if you absolutely must ship and intend to fix the underlying bug later. Do not leave it commented for more than a day — without it the bug becomes silent.

## "Supervisor tools (`read_topic_activity`, `inject_topic_message`) return errors"

**Cause.** Wrong layout — v2 had no sibling sessions visible. The tools probe `/workspace/sessions/sess-*` which only exists in v3.

**Fix.** Confirm `process.env.NANOCLAW_CONTAINER_MODEL === 'group'` inside the container and that `/workspace/sessions/` is the agent_group root (not a session root).

## "DM dialogue is fragmented into many sessions"

**Cause.** A messaging_group with `is_group=0` (DM) was wired with `session_mode='per-thread'`. Each Telegram reply_to_message_id spawns its own session.

**Fix.** Migration 017 collapses every per-thread DM wiring to `shared` and is idempotent. Re-run if you ever wire a new DM.

**Verify.** `SELECT session_mode FROM messaging_group_agents WHERE messaging_group_id IN (SELECT id FROM messaging_groups WHERE is_group=0);` should return only `shared`.
