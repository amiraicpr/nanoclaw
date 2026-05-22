# 05 — Security

The userbot is a fully-authenticated Telegram session. Treat it
accordingly.

## What a leaked session file lets an attacker do

The Telethon `.session` file is a SQLite database containing the
MTProto `auth_key` for the account. Anyone with the file can, without
your password and without 2FA, do everything the account can do:

- Read every message in every chat (including DMs).
- Send messages as you. Forward, delete, edit posts.
- Join / leave channels.
- Read your contact list, your phone number, your email (if you've
  added one).
- See your active sessions on other devices — and **terminate** them.
- If the account has admin rights anywhere, exercise them.
- Drain Telegram Stars / wallet, if linked.

**Treat the `.session` file as a password.**

## File-system hygiene

```bash
chmod 600 <NANOCLAW_ROOT>/telegram-scanner/data/telegram.session
chown <RUN_USER>:<RUN_USER> <NANOCLAW_ROOT>/telegram-scanner/data/telegram.session
```

On macOS, put the directory inside `~/Library/Application Support` or
your user-home dir, never anywhere world-readable.

The shipped `.gitignore` in the source repo already excludes
`data/*.session` — **never commit a session file.** If you've ever
done so, the only safe fix is:

1. Revoke the session immediately on the userbot account
   (Telegram → Settings → Devices → Terminate).
2. Rotate `api_id`/`api_hash` if practical.
3. Re-auth with `qr_reauth.py`.
4. Force-push the bad commit out of history (and accept it may have
   been mirrored already).

## `api_id` / `api_hash`

These are *not* secrets in the same league as `.session`. They
identify your *application*, not your *user*. They can still be abused
for rate-limiting and to associate API traffic with you, so don't put
them in public repos — but a leak doesn't grant account access.

Default storage:

| Storage | Pros | Cons |
|---------|------|------|
| macOS Keychain | OS-level access control, unlocked at login, no plaintext on disk except backups | macOS only |
| `.env` | Simple, cross-platform | Plaintext on disk; rely on file-perms |
| 1Password CLI / OneCLI vault | Centralised, auditable | Extra deploy step |

The shipped `server.py` prefers env vars, falls back to Keychain. If
you use a secrets manager, replace the `_kc_get()` calls or pass via
env at process start.

## Webhook URL

The bridge POSTs to `webhook_url` from `tenants/<name>.toml` with no
authentication. **This is intentional and safe IF the webhook is on
localhost.** The default `http://localhost:3000/webhook/telegram` is
not reachable from outside the host.

If you ever change `webhook_url` to a non-loopback address, add a
shared-secret header — both ends speak HTTP, so any token-in-header
scheme works. Trivial patch in `voice_bridge.py:_post_update`:

```python
headers = {"X-Bridge-Token": tenant.bridge_token}
r = await client.post(webhook_url, json=payload, headers=headers)
```

## MCP HTTP endpoint

`server.py` binds `:3002` on `0.0.0.0` by default
(`FastMCP("telegram-scanner", host="0.0.0.0", port=3002)`). For
single-host installs **change this to `127.0.0.1`** so the MCP server
is not reachable from outside:

```python
mcp = FastMCP("telegram-scanner", host="127.0.0.1", port=3002)
```

The bundle ships with `0.0.0.0` because that is what the source repo
runs (containers reach the host's gateway), but if your agent
containers are on the same host as the scanner you should bind to
loopback only.

## Sender allowlist (optional hardening)

By default the bridge relays from any sender in any subscribed
supergroup. If you want to relay only from specific human users (and
ignore relayed posts from other bots, channels-as-senders, etc.) — add
an allowlist in the tenant TOML and a guard in `voice_bridge.py`:

```toml
# tenants/<name>.toml
[supergroups]
sender_allowlist = [99999999, 50000000]   # numeric user_ids
```

```python
# voice_bridge.py — at the top of _handle_voice and _handle_document
allowed = set(getattr(tenant, "sender_allowlist", []) or [])
if allowed and event.sender_id not in allowed:
    return
```

This is **off by default** because the userbot already filters by
`chats=` (only events from subscribed supergroups). Add it if you have
mixed-audience supergroups and only want certain senders to be
relayed.

## 2FA on the userbot account

**Strongly recommended.** Cloud password (2FA) protects against
QR-login phishing — even if someone gets you to scan a malicious QR
code, they can't complete the login without the password. Store the
password in macOS Keychain under `nanoclaw-telegram-2fa-password` so
`qr_reauth.py` can handle re-auth automatically.

## Audit logging

The default `data/server.log` logs every tool call (with arguments)
and every voice-bridge POST. **It contains transcripts of every voice
message that flows through the bridge.** Treat `server.log` with the
same care as the session file — chmod 600, rotate, and don't ship to
public log-aggregation services unless you trust the destination.

If you don't want transcripts in the log, edit `voice_bridge.py:273`:

```python
# Change `len=%d` (just the length) — or omit the format spec entirely.
```

The current log line already prints only `len=N`, not the transcript
itself. But a transcript appears in the synthetic Update payload that
gets POSTed to the webhook — if the webhook receiver logs the request
body, that's where you'd see it. The default NanoClaw webhook
*doesn't* log bodies, but custom ones might.
