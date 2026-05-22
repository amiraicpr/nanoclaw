# Voice-bridge tenant — walkthrough

Scenario: you've installed the scanner for an agent named **Mila**
(install at `/Users/me/nanoclaw/mila-nanoclaw/`). Now you want to add
a second agent named **SafiAI** on the same host without spinning up a
second userbot account.

## 1. Drop a new tenant TOML

```bash
cd /opt/nanoclaw/telegram-scanner/tenants
cp ../templates/tenant.toml.example safiai.toml
```

Edit `safiai.toml`:

```toml
[install]
name = "safiai"
db_path = "/opt/nanoclaw/safiai-nanoclaw/data/v2.db"
env_path = "/opt/nanoclaw/safiai-nanoclaw/.env"
webhook_url = "http://localhost:3001/webhook/telegram"
cache_dir = "/opt/nanoclaw/safiai-nanoclaw/groups/telegram_main/wiki/cache/document-bridge"
bot_user_id = 7822334455

[supergroups]
auto_discover = true
```

Note SafiAI's webhook is on **port 3001** so it doesn't collide with
Mila's port 3000. The bridge routes by `event.chat_id`, so as long as
the two installs don't share supergroups (which they shouldn't —
installs are isolated identities), each supergroup's voice goes to the
right webhook.

## 2. Make sure the cache dir exists

```bash
mkdir -p /opt/nanoclaw/safiai-nanoclaw/groups/telegram_main/wiki/cache/document-bridge
chown <safiai-user>:<safiai-user> /opt/nanoclaw/safiai-nanoclaw/groups/telegram_main/wiki/cache/document-bridge
```

The path *must* be inside SafiAI's workspace mount so its containers
can read the files by the path embedded in relayed messages.

## 3. Reload the scanner

```bash
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
```

(Or on Linux: `sudo systemctl restart telegram-scanner.service`.)

## 4. Watch the log

```bash
tail -F /opt/nanoclaw/telegram-scanner/data/server.log
```

Expected:

```
[voice-bridge.config] Loaded tenant: mila (from mila.toml)
[voice-bridge.config] Loaded tenant: safiai (from safiai.toml)
[voice-bridge.config] Auto-discovered 4 supergroups for mila
[voice-bridge.config] Auto-discovered 2 supergroups for safiai
[voice-bridge] Voice + document bridge wired: tenants=[mila, safiai] chats=6
```

That's it. SafiAI is now served by the same userbot, with its own
webhook port, its own cache dir, its own Deepgram key (read from
`/opt/nanoclaw/safiai-nanoclaw/.env`), and its own
`bot_user_id`-based outbound filter.

## 5. Verify routing

Post a voice in a SafiAI supergroup:

```
[voice-bridge] Voice bridge → tenant=safiai POST status=200 chat=-1003888888888 msg=234 thread=1 sender=44444444 len=18
```

The synthetic Bot API Update arrives at `http://localhost:3001/webhook/telegram`,
not 3000.

## 6. Per-tenant Deepgram keys

The bridge resolves Deepgram in this order:

1. Process env `DEEPGRAM_API_KEY` (typically set in launchd plist for
   single-tenant backward compat — wins for all tenants when set).
2. Tenant's `env_path` (`.env` line starting with `DEEPGRAM_API_KEY=`).
3. macOS Keychain entry `nanoclaw-deepgram-api-key`.

If Mila has a paid Deepgram account but SafiAI is on its free tier,
put the keys in each install's `.env` and leave the process env
unset. The bridge caches the resolved key per-tenant
(`_DEEPGRAM_KEYS[tenant.name]`).

## 7. Auto-discovery refresh

You added the `safiai.toml` file before SafiAI's
`messaging_groups` table had any supergroup rows. That's fine — the
bridge's startup log will say:

```
[voice-bridge.config] Auto-discovered 0 supergroups for safiai
```

The next 15-min refresh tick will re-query SafiAI's DB and pick up any
supergroups added in the meantime. No scanner restart needed when an
operator adds a new supergroup to SafiAI from its admin interface.

If you want it immediate, just `launchctl kickstart` again.

## 8. Collision warnings

If two tenants accidentally claim the same `chat_id` (e.g. you tested
both installs in the same supergroup), you'll see:

```
chat_id -1003111111111 claimed by both mila and safiai — keeping mila
```

First tenant wins (alphabetical TOML order). To resolve, remove the
chat from one of the install's `messaging_groups` table.

## Recap

```
+---------------------+
| Telethon userbot    |
| (one account, one   |
|  .session file)     |
+----+----------------+
     |
     | subscribes to: -1003111... -1003222... -1003888... -1003999...
     |
     v
+----+--------+----+------------------------+----+------------------------+
|             |    |                        |    |                        |
v             v    v                        v    v                        v
[chat -1003111] [chat -1003222]      [chat -1003888]                [chat -1003999]
    \           /                          \           /
     \         /                            \         /
      mila tenant                            safiai tenant
      → POST http://localhost:3000/webhook    → POST http://localhost:3001/webhook
      → cache /opt/.../mila-.../document-bridge   → cache /opt/.../safiai-.../document-bridge
      → Deepgram key from mila's .env             → Deepgram key from safiai's .env
```

One service, N installs.
