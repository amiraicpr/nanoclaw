# 03 — Step-by-step installation

End-to-end walkthrough for a fresh host. Assumes macOS (launchd); for
Linux substitute the systemd block at the bottom.

Throughout this guide, `<NANOCLAW_ROOT>` is the directory where you put
the scanner — e.g. `/opt/nanoclaw` on Linux, `/Users/<you>/nanoclaw` on
macOS. `<INSTALL_NAME>` is the tenant identifier (e.g. `mila`,
`safiai`, `helen`).

## Step 1 — Lay out the directory

```bash
mkdir -p <NANOCLAW_ROOT>/telegram-scanner/{data,tenants}
cd <NANOCLAW_ROOT>/telegram-scanner
```

## Step 2 — Copy the templates

From this skill's `templates/` directory:

```bash
cp templates/server.py.template               server.py
cp templates/voice_bridge.py.template         voice_bridge.py
cp templates/voice_bridge_config.py.template  voice_bridge_config.py
cp templates/qr_reauth.py.template            qr_reauth.py
cp templates/requirements.txt                 requirements.txt
cp templates/.env.example                     .env
cp templates/tenant.toml.example              tenants/<INSTALL_NAME>.toml
```

`metrics.py` is referenced by `server.py` for the `@metrics.track`
decorator. The simplest implementation is a no-op wrapper — see
`installation/04-troubleshooting.md` for the minimum stub.

## Step 3 — Create the venv and install dependencies

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The dependencies are intentionally minimal:

```
telethon>=1.36
mcp>=1.0
httpx>=0.27
qrcode[pil]>=7.4      # only for qr_reauth.py
```

## Step 4 — Provision Telegram credentials

Go to <https://my.telegram.org/apps> and create an app (any name; any
platform). Copy `api_id` and `api_hash`.

Pick **one** of these storage strategies:

### Option A — macOS Keychain (recommended on macOS)

```bash
security add-generic-password -a "$USER" -s nanoclaw-telegram-api-id -w '<your_api_id>'
security add-generic-password -a "$USER" -s nanoclaw-telegram-api-hash -w '<your_api_hash>'
# Optional, only if your account has 2FA:
security add-generic-password -a "$USER" -s nanoclaw-telegram-2fa-password -w '<cloud_password>'
# Optional, for voice transcription:
security add-generic-password -a "$USER" -s nanoclaw-deepgram-api-key -w '<deepgram_key>'
```

### Option B — Environment variables (Linux, or if you don't want Keychain)

Edit `.env` from the template:

```ini
TELEGRAM_API_ID=12345678
TELEGRAM_API_HASH=abcdef...
DEEPGRAM_API_KEY=...        # optional
```

And in `server.py` and `qr_reauth.py`, replace the `_kc_get(...)` calls
with `os.environ[...]`. The shipped `server.py` already prefers
`TELEGRAM_API_ID` / `TELEGRAM_API_HASH` env vars if set, falling back
to Keychain.

## Step 5 — First-time QR login

```bash
.venv/bin/python qr_reauth.py
```

This writes a QR PNG to `/tmp/nanoclaw-qr-login.png`. Open it in your
host's image viewer (or `open /tmp/nanoclaw-qr-login.png` on macOS) and
scan from your Telegram mobile app:

> Settings → Devices → Link Desktop Device → scan

On success the helper writes `data/telegram-new.session`. Promote it to
the live session:

```bash
mv data/telegram-new.session data/telegram.session
```

If the helper printed `state: need_2fa`, your account has a cloud
password and you need to either store it in the Keychain (above) or
hard-code into a slightly modified `qr_reauth.py`.

## Step 6 — Configure your tenant

Edit `tenants/<INSTALL_NAME>.toml`:

```toml
[install]
name = "<INSTALL_NAME>"
db_path = "<NANOCLAW_ROOT>/<INSTALL_NAME>-nanoclaw/data/v2.db"
env_path = "<NANOCLAW_ROOT>/<INSTALL_NAME>-nanoclaw/.env"
webhook_url = "http://localhost:3000/webhook/telegram"
cache_dir = "<NANOCLAW_ROOT>/<INSTALL_NAME>-nanoclaw/groups/telegram_main/wiki/cache/document-bridge"
bot_user_id = 0000000000   # numeric user_id of YOUR bot (the one delivering messages)

[supergroups]
auto_discover = true
# chat_ids = [-1003111111111]   # uncomment if not using auto-discovery
```

**Mandatory edits:**

- `name` — used in log lines and for collision warnings.
- `db_path` — must exist and be the NanoClaw install's central SQLite.
- `webhook_url` — the install's webhook port (`3000` for the first
  install, increment for additional ones).
- `cache_dir` — where attachments land. Must be **inside the install's
  workspace mount** so the agent containers can read it.
- `bot_user_id` — your bot's numeric id (run
  `https://api.telegram.org/bot<TOKEN>/getMe` once). Used to skip
  echoes of the bot's own outbound voice messages.

If your install isn't NanoClaw, set `auto_discover = false` and list
the supergroup chat_ids explicitly.

## Step 7 — Make `cache_dir` readable by the agent container

The cache dir is `cache_dir` on the host (e.g.
`<NANOCLAW_ROOT>/<INSTALL_NAME>-nanoclaw/groups/telegram_main/wiki/cache/document-bridge`)
and should appear as `/workspace/global/wiki/cache/document-bridge`
inside the agent container. In NanoClaw v2, this happens automatically
if the cache dir is under `<install>/groups/<group>/wiki/` — that path
is already mounted as `/workspace/global/wiki/`. For other layouts,
add a mount in your container runner.

```bash
mkdir -p "<NANOCLAW_ROOT>/<INSTALL_NAME>-nanoclaw/groups/telegram_main/wiki/cache/document-bridge"
```

## Step 8 — First smoke test (stdio mode)

Don't install the service yet — just make sure things work:

```bash
.venv/bin/python server.py stdio
# (Press Ctrl-C after a few seconds.)
```

If you see log lines like `Telegram client connected` and `Loaded
tenant: <INSTALL_NAME>`, you are golden. Common failures:

- `Keychain secret 'nanoclaw-telegram-api-id' not found` → step 4
  didn't take effect.
- `Auto-discovered 0 supergroups for <INSTALL_NAME>` → either you have
  no supergroups in the DB yet (normal for a brand new install), or
  the SQL schema differs from NanoClaw v2 (edit
  `voice_bridge_config.py:discover()`).

## Step 9 — Install the launchd service (macOS)

```bash
cp templates/com.example.scanner.plist.template \
   ~/Library/LaunchAgents/com.nanoclaw.telegram-scanner.plist
```

Edit the file and replace **every `<NANOCLAW_ROOT>`** with the real
path. The plist runs `server.py http` so it serves MCP on `:3002`
and the voice bridge in the same loop.

Load:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.nanoclaw.telegram-scanner.plist
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
```

Tail logs:

```bash
tail -F <NANOCLAW_ROOT>/telegram-scanner/data/server.log \
        <NANOCLAW_ROOT>/telegram-scanner/data/server.err.log
```

Expected log lines:

```
[telegram-scanner] Telegram client connected
[voice-bridge.config] Loaded tenant: <INSTALL_NAME>
[voice-bridge.config] Auto-discovered 3 supergroups for <INSTALL_NAME>
[voice-bridge] Voice + document bridge wired: tenants=[<INSTALL_NAME>] chats=3
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:3002 ...
```

## Step 9 (Linux variant) — systemd service

```bash
sudo cp templates/scanner.service.template \
        /etc/systemd/system/telegram-scanner.service
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-scanner.service
journalctl -u telegram-scanner.service -f
```

Edit the `.service` file and replace `<NANOCLAW_ROOT>` and
`<RUN_USER>` with real values before reloading.

## Step 10 — Wire the agent

In your agent's MCP config (Claude Agent SDK / Cursor / etc):

```ts
mcpServers: {
  "telegram-userbot": {
    type: "http",
    url: "http://localhost:3002/mcp",
  },
}
```

Spawn an agent and ask it `list_my_chats(limit=10)` — you should get
a JSON array of chats the userbot is in. If yes, every other tool
works too.

## Step 11 — Verify voice bridge

In a supergroup where the userbot is a member and your bot is also
present (and the supergroup is in the install's `messaging_groups`),
post a voice message. Watch `data/server.log`:

```
Voice bridge → tenant=<INSTALL_NAME> POST status=200 chat=-1003... msg=987 thread=142 sender=99999999 len=42
```

Status 200 means your webhook accepted it. Your agent should now see a
new text inbound starting with `🎙️ [Ns voice via userbot]: …`.

## Step 12 — Add additional tenants

Drop a second `tenants/<other>.toml` file with the second install's
paths and:

```bash
launchctl kickstart -k gui/$(id -u)/com.nanoclaw.telegram-scanner
```

Both installs are now served by the same userbot session. See
`examples/voice-bridge-tenant-example.md` for a real-world walkthrough.

## Recap

| What you have now |
|---|
| One Telethon session, one MTProto connection, one host service |
| MCP server on `:3002`, ~25 tools |
| Voice + document bridge into one or more webhook receivers |
| Auto-discovery of new supergroups (15-min refresh) |
| QR re-auth helper for next time the session needs refreshing |
