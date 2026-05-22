# 04 — Troubleshooting

Eight known issues with verified fixes.

---

## 1. `Keychain secret 'nanoclaw-telegram-api-id' not found`

**Cause.** `server.py` defaults to reading credentials from macOS
Keychain. Either you skipped step 4, or you're on Linux.

**Fix.** On macOS, run the `security add-generic-password ...`
commands from `installation/03-step-by-step.md` step 4. On Linux, set
the env vars in `.env`:

```ini
TELEGRAM_API_ID=12345678
TELEGRAM_API_HASH=abcdef...
```

`server.py:84-85` already checks env vars first — they win over
Keychain. The launchd plist passes them through `EnvironmentVariables`.

---

## 2. `metrics.py` not found / `ImportError: No module named metrics`

**Cause.** The shipped `server.py` does `import metrics` for the
`@metrics.track(...)` decorator. We chose not to ship the metrics
module verbatim since it's mostly tied to the source repo's needs.

**Fix.** Drop in a minimal stub next to `server.py`:

```python
# metrics.py — minimal no-op stub
import functools, time
_calls = {}

def track(name):
    def deco(fn):
        @functools.wraps(fn)
        async def w(*a, **kw):
            t = time.time()
            _calls.setdefault(name, []).append(t)
            return await fn(*a, **kw)
        return w
    return deco

def snapshot():
    return {"calls": {k: len(v) for k, v in _calls.items()}}
```

Or remove every `@metrics.track(...)` decorator if you don't want
metrics at all.

---

## 3. `Auto-discovered 0 supergroups for <name>`

**Cause.** Either the install genuinely has no supergroups in
`messaging_groups` yet, or the SQL schema doesn't match what
`voice_bridge_config.py:discover()` expects.

**Fix.**

```bash
sqlite3 "<db_path>" "SELECT platform_id FROM messaging_groups WHERE platform_id LIKE 'telegram:-100%' AND is_group = 1;"
```

If that returns rows but the bridge still discovers 0, your schema
probably uses a different column name. Edit
`voice_bridge_config.py:discover()` — the SQL is right there at lines
91-98 and trivial to adapt.

If you don't use NanoClaw at all, set `auto_discover = false` in your
tenant TOML and list `chat_ids = [-1003..., ...]` explicitly.

---

## 4. Voice messages in forum supergroups don't reach the agent

**Symptoms.** Text messages relay fine. Voice messages from forum
topics never appear in the agent's prompt — no log line for them in
`server.log`.

**Cause.** This is exactly the Bot-API forum-voice gap the bridge
exists to fix. Without the bridge, voice in forum mode is silently
dropped by Telegram. With the bridge:

```
[voice-bridge] Voice bridge → tenant=<name> POST status=200 chat=-1003... msg=987 thread=142 ...
```

Check, in order:

1. The bridge is running: `grep "Voice + document bridge wired"
   data/server.log`. If absent, the bridge didn't initialise — see
   issue #5.
2. The supergroup is subscribed: the same log line tells you `chats=N`.
   N must include this chat. If not, the auto-discovery query didn't
   find it — see issue #3.
3. The userbot is a member: open Telegram on the userbot account and
   verify it's in that supergroup. Bot membership doesn't help here.
4. The dedup window: the bridge skips a `(chat_id, msg_id)` it's seen
   in the last 60 s. If you're testing repeatedly with the same
   forwarded voice, post a fresh one.

---

## 5. `Voice bridge setup failed: ...` on startup

**Cause.** `voice_bridge.register_bridge(client)` raises before the
MCP server starts. By design this is caught (`server.py:1438`) so MCP
keeps working — but the bridge is dead until restart.

**Fix.** Read the full traceback from `data/server.err.log`. Common
sub-causes:

- Tenants dir missing: `mkdir -p tenants/` and put at least one
  `.toml` in it.
- Tenant TOML syntax error: `python3 -c "import tomllib; tomllib.load(open('tenants/foo.toml','rb'))"`
  surfaces the line.
- The DB at `db_path` is locked because another process is mid-write.
  The bridge uses `mode=ro` URI so this is rare — but if you see it,
  add `_journal_mode=wal` to the install's NanoClaw config.

---

## 6. `Failed to set chat photo: Image file not found: /workspace/group/...`

**Cause.** `image_path` was passed from a container, but
`telegram-scanner` runs on the host and can't see container-only
paths.

**Fix.** Two options:

1. **(Preferred)** Pass `image_base64` instead of `image_path`. Every
   image-accepting tool supports both, and base64 avoids the
   filesystem-isolation problem entirely.
2. Use `/workspace/global/...` paths — these are auto-translated by
   `_resolve_host_path()` to host paths, assuming the `NANOCLAW_REPO`
   env var is set in the launchd plist.

---

## 7. `Telethon ... PhoneCodeExpiredError` / session is stale

**Cause.** Long-idle session (> 6 months), Telegram cycled the auth
token, or the operator killed the session from Settings → Devices.

**Fix.** Re-run `qr_reauth.py`:

```bash
.venv/bin/python qr_reauth.py
mv data/telegram-new.session data/telegram.session
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
```

Status JSON at `/tmp/nanoclaw-qr-status.json` lets a host orchestrator
poll progress without parsing stdout.

---

## 8. `FloodWaitError: A wait of N seconds is required`

**Cause.** Telegram rate-limited the userbot. Most commonly happens
on:

- Bulk subscribe/join sequences (more than ~10/min).
- Tight loops scanning many channels.
- Large `iter_messages` walks at high concurrency.

**Fix.** Honour the wait. Telethon raises `FloodWaitError.seconds`
which is gospel — sleep that long, then retry. For long waits (> 24
hours), do not retry on the same account: rotate to a different userbot
or wait it out. Don't try to circumvent by switching IPs — Telegram
tracks by `api_id`/`auth_key`, not IP.

If this happens repeatedly:

- Add explicit `asyncio.sleep(0.5)` between calls in a tight scan.
- Cache channel entities (`client.get_entity` is cheap but cumulative).
- Don't re-resolve usernames on every call — store the entity once.

---

## Bonus: silently-dead bridge after a launchd restart

**Symptom.** No errors anywhere, but voice messages stop arriving in
the agent context.

**Cause.** Telethon's session DB was open from a previous process when
launchd `kickstart`ed; the new process got a clean MTProto connection
but no `NewMessage` handlers were re-wired because
`voice_bridge.register_bridge()` was skipped due to an event-loop
mismatch.

**Fix.** `launchctl bootout` + `bootstrap` (full unload/reload) rather
than `kickstart`. Or in `server.py`, guard
`asyncio.get_event_loop()` with an `asyncio.new_event_loop()` fallback.
The current main wraps the whole thing in `asyncio.run()` so this
should not happen — but if you see it, it usually means a custom
patch reused a stale loop.
