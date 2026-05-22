---
name: supergroup-topics
description: >
  Make a nanoclaw install handle Telegram supergroups with forum topics —
  one session per topic, correct routing in both directions, voice and document
  bridge for forum-mode chats that the Bot API silently drops, and a supervisor
  view so the General-topic agent can coordinate sibling topic agents.
trigger: forum topics | supergroup | per-thread session | voice in supergroup | topic name | thread_id routing
---

# supergroup-topics — Telegram forum topics for nanoclaw v3

This skill packages everything we needed to make Mila work in Telegram supergroups with forum mode enabled, where each topic ("General", "AI News", "Books", …) is conceptually a separate conversation. The receiving install copies the templates here into its own tree, runs the migrations, restarts, and gets the same behaviour.

## What you get

- One **session per topic**, not one session per supergroup. The same agent_group container serves all of them; each topic has its own jsonl history, its own outbound, its own pending state.
- The agent always knows **which topic it is in**. A per-turn `<session_context>` block carries `thread_id`, `topic_name`, `channel`, `platform_id`, and `is_group_thread` into the system prompt.
- Outbound messages route back to the **right topic** instead of leaking into General. A hard-fail guard refuses to deliver a supergroup message with a null thread_id.
- **Voice, video, audio, and document** attachments in forum-mode supergroups become real inbound messages. The Bot API does not push these to bots inside forum supergroups; a Telethon userbot bridge transcribes voice via Deepgram and POSTs a synthetic update.
- The **General agent can read and inject messages** into sibling topic sessions of the same supergroup. Useful for «I'm coordinating from General, please go pick up the new lead in topic Books».
- **DM sessions stay shared.** A migration collapses DMs back to a single session per (user, agent_group) so a long private dialogue is one thread, not 17.

## When this skill applies

You want this if you have, or are about to add, at least one Telegram supergroup with forum mode enabled and you want different topics to behave like different conversations with their own context. Concrete example from Mila: she runs in eight supergroups (telegram, AI Business Club, octo, instagram, youtube, clients, inbox, partners) with anywhere from 4 to 30 topics each — roughly 80 active per-topic sessions, all served by eight v3 group containers.

You do not want this if you only have DM channels and standard groups. The work is real and changes a lot of code paths.

## What needs to be true before you start

See `installation/01-prerequisites.md` for the full list. The short version:

- nanoclaw v2 codebase, ideally already migrated to v3 (container-per-agent-group). The skill assumes v3.
- A running `telegram-scanner` with an authenticated Telethon userbot session (needed for topic names and the voice/document bridge).
- An empty pair of migration slots — Mila used 016 and 017; pick whatever is next in your tree.
- A Deepgram or Groq API key for voice transcription.
- A Telegram bot added to the supergroup as admin with permission to post in topics.

## The 12 pieces, briefly

1. **`messaging_group_agents.session_mode='per-thread'`** for supergroups, `'shared'` for DMs. Migration 017 collapses any DM wirings that drifted into per-thread.
2. **`session_routing` populated** at both session creation and v3 group container spawn. Commits `42336ac`, `b2e4e5a`. Backfill script for sessions born before the fix: `scripts/backfill-routing-v3.ts` (commit `2fde3c8`).
3. **`/workspace/.current-session` marker file** written by `multi-session-poll-loop.ts` before each session's SDK turn, so the long-lived MCP stdio subprocess knows which session it is servicing on each tool call.
4. **`getInboundDb` / `getOutboundDb` re-resolve from the marker** on every call. Without this the MCP subprocess pins to the alphabetically-first session at boot, which is always General, and every topic message bleeds to General. Commit `d6b6967`.
5. **Explicit `session_id` plumbing** through every MCP tool. New primitives `readCurrentSessionIdRequired()` + `openSessionDbs(sessionId)` are called at handler entry; session-scoped DB handles flow as arguments instead of being pulled from module-level singletons. Commits `3dd6757`, `8fa93f5`, `53c2de4`, `5635a0c`, `ac3f86d`, `fce8c1a`, `f3b10ac`. This is the structural fix that makes the bug from item 4 unrepresentable in new code.
6. **`<session_context>` prompt injection** per turn, in `multi-session-poll-loop.ts`. Commit `7459d01`, extended with `topic_name` in `0e6bfcf`.
7. **`telegram_topics` side-table** — migration 016 — populated by `scripts/fetch-telegram-topics.ts` (TS) calling `scripts/_fetch-topics.py` (Telethon). Daily cron via launchd plist. Commits `099220c`, `78c110c`, `ad8bb62`, `612ceb7`, `0e6bfcf`.
8. **Hard-fail on null `thread_id` for Telegram supergroups** in delivery — `src/channels/chat-sdk-bridge.ts`. Commit `338c69f`. Refuses to silently route to General when something upstream loses the thread_id.
9. **v3-aware `sweepSession`** — `src/host-sweep.ts` dispatches to `isGroupContainerRunning(agentGroupId)` instead of the per-session map. Commit `18b53cb`. Without it, the 60s sweep resets `processing` rows under a v3 container that is happily working.
10. **Voice bridge** — `telegram-scanner/voice_bridge.py`. Telethon userbot subscribes to NewMessage in the configured supergroups, transcribes voice via Deepgram, POSTs a synthetic Bot API update to the nanoclaw webhook. Needed because Bot API does not push voice into forum supergroups even with `can_read_all_group_messages=true`.
11. **Document/video/audio bridge** — same `voice_bridge.py`, extended to relay non-voice attachments as synthetic updates carrying file metadata.
12. **Supervisor MCP tools** — `container/agent-runner/src/mcp-tools/supervisor.ts`: `read_topic_activity(thread_id, limit)`, `inject_topic_message(thread_id, text)`, `list_forum_topics(channel)`. Lets the General-topic agent see and coordinate sibling topic-agents inside the same v3 container.

## Authorship

Built and stabilised in Mila (mila-nanoclaw) between 2026-05-17 and 2026-05-18. Packaged as a skill on 2026-05-17. Receivers can run `git show <commit>` against the Mila repo for the reference implementation behind any of the snippets in `templates/`.

## What this skill does NOT do

- It does not run the install for you. Every `templates/*` file is a copy-paste source. The receiving party patches their own tree.
- It does not handle non-Telegram channels with topic semantics (Slack threads, Discord threads, Matrix rooms). The architecture would extend, but only the Telegram path is shipped here.
- It does not migrate v2-layout session directories to v3. That is a separate skill / migration step.
- It does not configure your bot's `allowed_updates`, register your Telegram app, or authenticate the userbot. You do that once, ahead of time.
