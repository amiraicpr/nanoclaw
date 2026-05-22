# 02 — Architecture

This file explains **why** each of the 12 pieces is needed. If you skip it and just copy the templates, the install will probably work, but the next time something drifts you will not know which knob to turn.

## The problem in one paragraph

A Telegram supergroup with forum mode enabled is, from Telegram's side, one chat with many `message_thread_id` values. Each topic is conceptually a separate conversation: General is the front desk, "Books" is a topic for reading discussions, "AI News" is another, and so on. NanoClaw's v3 model runs one container per `agent_group`, polling all sessions of that group from inside via `multi-session-poll-loop.ts`. To handle a forum supergroup correctly the host has to (a) split it into one session per topic, (b) route inbound and outbound to the right topic, (c) tell the agent which topic the current turn is from, and (d) recover voice and document messages the Bot API silently drops.

## Inbound flow — text

```
Telegram supergroup
    │  message_thread_id = 178 ("Books")
    ▼
Bot webhook → src/channels/telegram/adapter.ts
    │  encodes thread_id = "telegram:-1003766101438:178"
    ▼
src/router.ts: resolveSession(agentGroupId, messagingGroupId, threadId)
    │  session_mode = 'per-thread' → one session per (ag, mg, thread_id)
    │  on session creation: writeSessionRouting(ag, sess)        ← fix #2
    ▼
inbound.db ← write messages_in row with thread_id
    ▼
wake v3 group container (or it's already running)
    │
    ▼
container/agent-runner/multi-session-poll-loop.ts
    │  for each session with pending work:
    │    write /workspace/.current-session                       ← fix #3
    │    build <session_context thread_id=… topic_name=…>        ← fix #6
    │    prepend to systemContext.instructions
    │    call SDK.query(...)
    │
    ▼ (SDK fans out tool calls)
MCP stdio subprocess (one per container)
    │  for each tool call:
    │    readCurrentSessionIdRequired()                          ← fix #5
    │    openSessionDbs(sessionId)
    │    use those handles for the rest of the handler
    │    (getInboundDb/getOutboundDb also re-resolve via marker) ← fix #4
    │
    ▼ outbound.db writes
host delivery polls outbound.db
    │  hard-fail if thread_id null && platformId starts telegram:-100  ← fix #8
    │
    ▼
Telegram supergroup, **same topic**, response posted.
```

## Inbound flow — voice / document

The Bot API breaks here. Even with `can_read_all_group_messages=true`, voice and most attachments in forum supergroups never reach your webhook. The recovery path:

```
Telegram supergroup, voice message in topic "Books"
    │
    ▼
telegram-scanner (Telethon userbot) — already a member of the chat
    │  NewMessage handler in voice_bridge.py
    │  downloads .ogg, transcribes via Deepgram (model=nova-2, language=ru)
    │  formats text = "[voice 0:14] <transcript>"
    │
    ▼
POST http://localhost:3000/webhook/telegram
    │  body = synthetic Telegram Update object
    │  - message.from = real human sender
    │  - message.chat.id = supergroup
    │  - message.message_thread_id = 178
    │  - message.text = "[voice …] …"
    │
    ▼ (Identical from here on to a normal text inbound)
```

Documents and video go through the same bridge with file metadata in the synthetic update body.

## Outbound flow

```
agent decides to send a message in this topic
    │
    ▼
MCP tool: send_message({ text, ... }) — agent does NOT pass thread_id
    │  handler: readCurrentSessionIdRequired() → sessionId          ← fix #5
    │  openSessionDbs(sessionId) → outbound handle
    │  read this session's destinations → resolve channel + thread
    │  write messages_out row with the right thread_id
    │
    ▼
host delivery loop picks up messages_out
    │  src/delivery.ts → adapter.deliver(platformId, threadId, msg)
    │  src/channels/chat-sdk-bridge.ts: if threadId null and
    │  platformId starts with telegram:-100 → throw                ← fix #8
    │
    ▼
Telegram Bot API: sendMessage(chat_id=…, message_thread_id=178, text=…)
```

## Why every fix is on the list

- **#1 session_mode + DM collapse.** If supergroups are wired `'shared'` you only get one session no matter how many topics. If DMs are wired `'per-thread'` (which we observed for ag_39180d1a0182) every reply_to_message_id spawns its own session and a long DM dialogue fragments into dozens.
- **#2 routing population.** `session_routing` is what the container reads to know which channel/thread it is on. v2 writes it on every spawn; v3's spawn used to skip the call, so v3-born sessions had empty `session_routing` and no signal at all.
- **#3 marker file.** The MCP stdio subprocess is spawned ONCE per container lifetime. `process.env` mutations in the parent never reach it. A file is the only way to tell it "you are now servicing session sess-12345".
- **#4 re-resolve per call.** Without it, the MCP subprocess opened `outbound.db` at boot for the alphabetically-first session (always General) and never let go. Every reaction, edit, and reply from every topic landed in General.
- **#5 explicit session plumbing.** Even with the marker, a tool handler that pulls `getOutboundDb()` from a singleton at top of file is a tripwire — the first read wins, and you are back to the General-bleed bug. Passing `sessionId` and `openSessionDbs(sessionId)` makes the bug physically unrepresentable in new code.
- **#6 prompt context.** The formatter strips `thread_id` / `platform_id` from per-message XML on purpose (the agent should not have to think about routing on every line). With multiple sessions in one container, the agent has no other signal about which topic it is in, and defaults to assuming General. Per-turn header injection fixes it.
- **#7 topic-name table.** Without it, the prompt shows `thread_id: telegram:-1003766101438:178` and the agent has to guess what 178 is. With it, the prompt also carries `topic_name: Books`.
- **#8 hard-fail.** A regression of class #4 used to silently route to General. Now it throws.
- **#9 v3-aware sweep.** The 60s sweep uses `isContainerRunning(session.id)` which returns false for v3 because v3 tracks containers per agent_group. Without the dispatch, sweep reset processing rows under a v3 container that was happily working.
- **#10 voice bridge.** Bot API limitation, no workaround other than a userbot.
- **#11 document bridge.** Same surface, same fix, just extended.
- **#12 supervisor tools.** General is a coordinator role. Without these tools, the General agent has no programmatic way to peek into sibling topics or pull a topic agent's attention.

## What stays the same as v2

Everything not in this list. The two-DB session split, heartbeat file, OneCLI credential injection, MCP tool registry, channel adapters — all unchanged. This skill is purely additive at the architecture level.
