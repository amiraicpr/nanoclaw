# 01 — Prerequisites

Before you start copying templates, make sure the receiving install actually has the pieces this skill assumes.

## Codebase

- **nanoclaw v2 or later.** The skill patches files like `src/session-manager.ts`, `src/container-runner-v3.ts`, `container/agent-runner/src/db/connection.ts`, `container/agent-runner/src/multi-session-poll-loop.ts`. If you do not have these paths, you are on something older.
- **v3 container-per-agent-group model.** The skill is written for v3. If the install still spawns one container per session (v2 layout, flat `sess-*` dirs at the agent_group root), migrate to v3 first. Symptom of a wrong-layout install: the bug fixes from this skill have no surface to land on — there is no `multi-session-poll-loop.ts`, no shared MCP subprocess across sessions.

## Telegram-side

- A **Telegram bot** added to your supergroup as **admin** with permission to post in topics. Without admin, the Bot API will not forward topic messages to your webhook at all.
- The bot's `allowed_updates` should at minimum include `message` and `callback_query`. Add `message_reaction` only if you also want inbound reactions (Bot API 7.0+); not required for the topic features.
- A **Telethon userbot session** authenticated against a real Telegram account that is also a member of every supergroup you care about. This is what `telegram-scanner` runs. The userbot is mandatory because:
  - The Bot API does not return forum topic names; only the userbot can call `GetForumTopicsRequest`.
  - The Bot API does not push voice / video / audio / document messages to bots in forum-mode supergroups even with `can_read_all_group_messages=true`. The bridge in `voice_bridge.py` is the only way to recover them.
- At least one Telegram supergroup with **forum mode enabled**. Without forum mode there are no topics and most of this skill is moot.

## Secrets

- **`DEEPGRAM_API_KEY`** (preferred) or **`GROQ_API_KEY`** in `telegram-scanner`'s environment or in the host `.env`. Used for voice transcription. The bridge will still relay voice messages without a key, but with an empty transcript.
- **`TELEGRAM_API_ID` + `TELEGRAM_API_HASH`** available to the topic-fetch script. Mila reads these from macOS Keychain (`security find-generic-password -s nanoclaw-telegram-api-id …`); the template documents that path. Other installs may want plain env vars — adjust `_fetch-topics.py` accordingly.

## Migration slot numbers

The reference implementation uses migration **016** (`telegram_topics`) and **017** (`dm-shared-session`). Inspect `src/db/migrations/index.ts` in your tree and pick the next free numbers. Renumber the template files before copying. The migration framework will refuse to apply a number it has already seen, so this matters.

## Optional but recommended

- A working **launchd** (macOS) or **systemd** (Linux) setup, so the daily topic-refresh cron has somewhere to live. The plist template assumes launchd; a systemd timer is straightforward to derive.
- A `logs/` directory under the install root for the cron's stdout/stderr. Mila uses `/Users/milagpt/nanoclaw/mila-nanoclaw/logs/fetch-telegram-topics.{out,err}.log`.
- An **admin DM** wired up — useful when you want the General-topic agent to escalate cross-topic decisions via `mila://main` or the equivalent in your install.

## Sanity check before you start

Run these three commands. If any of them fails, fix that first.

```bash
# 1. v3 layout — should print at least one ag root with a sessions/ subdir
ls -d data/v2-sessions/ag_*/sessions/ 2>/dev/null

# 2. Userbot session present
ls -la <path-to-telegram-scanner>/data/telegram.session

# 3. At least one forum supergroup in messaging_groups
sqlite3 data/v2.db "SELECT id, platform_id, display_name FROM messaging_groups WHERE is_group=1 AND platform_id LIKE 'telegram:-100%';"
```

If all three look healthy, continue to `02-architecture.md`.
