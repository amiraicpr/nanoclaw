# telegram-userbot — MTKruto-based Telegram user-API integration

A NanoClaw plugin that adds **user-account** Telegram access alongside the
default Bot API. Lives next to the host because the channel adapter
(`src/channels/telegram-user.ts`) plugs into NanoClaw's adapter registry,
but its scripts (auth, channel management, bulk fetch) live here so they're
discoverable as a unit and stay out of the core `scripts/` namespace.

## Why a userbot (when there's already a bot)?

- **Sees all messages.** A regular Telegram user account receives every
  message in every chat it's a member of — no privacy-mode restriction
  like the Bot API has in groups.
- **Reads channel history.** `client.getHistory(...)` returns the last N
  messages from any public channel the userbot has joined. Bots can't do
  this; they only see messages going forward.
- **Can join public channels.** `client.joinChat('username')` subscribes
  the userbot. From that point on every new post is visible.

We use it for two things today:
1. **Live adapter** (`src/channels/telegram-user.ts`) — NanoClaw routes
   DMs and group messages from the userbot account through to agents,
   same as the bot adapter does.
2. **CPR media-analytics collector bridge** — the Python collector
   (`plugins/cpr-media-analytics/`) shells out to `scripts/collect-for-cpr.ts`
   to pull the last 50 messages from each configured channel every 4h.

## Setup (one-time)

1. **Acquire a dedicated Telegram account.** Use a separate phone number;
   sharing your personal account triggers "two IPs" auth errors and
   eventually session revocation.
2. **Get API ID / hash** from <https://my.telegram.org/apps> (logged in
   under the new account).
3. Put credentials in `~/nanoclaw/.env`:
   ```
   TELEGRAM_USERBOT_API_ID=...
   TELEGRAM_USERBOT_API_HASH=...
   TELEGRAM_USERBOT_PHONE=+998...
   ```
4. Authorize — pick **one** of:
   - **SMS:** `pnpm exec tsx plugins/telegram-userbot/scripts/setup.ts`
     (interactive — enter phone, paste OTP from Telegram app).
   - **QR:** `pnpm exec tsx plugins/telegram-userbot/scripts/setup-qr.ts`
     (renders a QR PNG to `$TMPDIR/userbot-qr.png`, scan it from the
     account's Telegram app under Settings → Devices → Link Desktop).
5. Session lands in `~/.nanoclaw-secrets/telegram-userbot/`. Never check
   that path in — it's account credentials.

## What's in here

| File | What it does |
|------|--------------|
| `scripts/setup.ts` | Interactive SMS auth. |
| `scripts/setup-qr.ts` | QR-code auth, for headless / over-Telegram operation. |
| `scripts/getme.ts` | Sanity check: prints the authorized account info. |
| `scripts/listen-diag.ts` | 30-second diagnostic listener — useful when the host adapter looks silent. |
| `scripts/search-channels.ts` | `contacts.search` for finding the correct `@username` of public channels. |
| `scripts/subscribe.ts` | One-shot `joinChat` for a list of channels. |
| `scripts/subscribe-batched.ts` | Same but in batches with 5+ min pauses, for staying under Telegram flood-wait. |
| `scripts/fetch-recent.ts` | Pull the last N messages from every subscribed channel; writes JSON. |
| `scripts/collect-for-cpr.ts` | The CPR collector bridge: stdin JSON of channels → stdout JSON of new posts. |
| `scripts/voice-test.ts` | Find a voice message in a subscribed channel, download it, run Deepgram, print the transcript. |

## Integration points

- **Channel adapter:** `src/channels/telegram-user.ts` (in core, not in
  the plugin) registers a `telegram-user` adapter with the channel
  registry. `supportsThreads: true` → forum-topic messages route to
  per-topic sessions; replies use `messageThreadId` so they land in the
  same topic.
- **Session storage:** `~/.nanoclaw-secrets/telegram-userbot/` —
  MTKruto's `StorageLocalStorage` writes session keys here. Must not be
  mounted into agent containers.
- **Transport:** all scripts use `transportProviderWebSocket({ wss: true })`.
  The default TCP transport hangs on macOS when the local network drops
  raw outbound to Telegram DC IPs; WSS rides over 443 and works
  everywhere TLS does.

## Gotchas

- **`Could not resolve authentication method` / `connection.is not open`
  on disconnect** — both are MTKruto warnings emitted after a successful
  run; the data has already been written. Ignore.
- **`USERNAME_NOT_OCCUPIED` / `USERNAME_INVALID`** — the handle either
  was renamed or never existed. Use `scripts/search-channels.ts` with the
  outlet's display name to find the current handle.
- **`FLOOD_WAIT_<seconds>`** — Telegram is rate-limiting bulk joins.
  `scripts/subscribe-batched.ts` defaults to 5-channel batches with
  5.5-minute pauses, which stays under the threshold.
- **Live updates not arriving in the host adapter** — usually means
  another MTKruto client is connected on the same session
  simultaneously. Only one consumer per session can receive updates.
