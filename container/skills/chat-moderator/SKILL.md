---
name: chat-moderator
description: Operate the «Chat Moderator» plugin — a long-running MTKruto userbot daemon that welcomes new members, moderates spam (hybrid regex + LLM), and collects engagement metrics across configured Telegram discussion groups. Use when the operator asks about discussion-group moderation, spam patterns, welcome messages, engagement views/reactions, or general «как наши чаты живут». Triggers on Russian phrases: «модерация», «удали правило», «добавь паттерн», «приветствие», «engagement», «views», «топ постов», «спам в чате», «кого банить», «что в дискуссиях».
---

# Chat Moderator — Operator Skill

This skill describes the **Chat Moderator plugin** (`plugins/chat-moderator/`) — a standalone MTKruto-userbot daemon that handles discussion-group housekeeping. As the operator-facing agent, you help the team inspect, tune, and audit it.

## What it does

Three concurrent jobs in one daemon process, supervised by launchd (KeepAlive=true, auto-restart on crash):

1. **Welcomes new members** of configured discussion groups with a per-group, per-language greeting that mentions the joiner. Auto-deletes after a configurable delay (default 5 min) so the chat stays clean.
2. **Hybrid spam moderation** — for every text message in a configured group:
   - Step 1: regex check against the `spam_patterns[]` list (fast/free).
   - Step 2: if regex misses and the message is ≥ `llm_min_chars` and `llm_fallback` is on, calls Claude Haiku 4.5 via OpenRouter for an `ok`/`spam` verdict.
   - If verdict is spam: delete the message + alert the configured ops chat with reason + snippet.
3. **Engagement collector** — every `interval_seconds` (default 4 h), polls views / forwards / reactions for the last `max_posts` posts per configured channel via MTProto and writes one snapshot row to `engagement.db`'s `post_metrics` table. Each snapshot is its own row → historical curves are queryable.

## Where it lives (in this install)

| File | Path |
|---|---|
| Config (this install) | `/workspace/extra/chat-moderator/config.tashkent.json` (read-only mount) |
| Daemon source | `/workspace/extra/chat-moderator/src/daemon.ts` |
| launchd plist | `/workspace/extra/launchagents/com.cpr.chat-moderator.plist` (read-only) |
| Engagement DB | `/workspace/extra/chat-moderator/data/engagement.db` |
| Logs (out + err) | `/workspace/extra/nanoclaw-logs/chat-moderator.{out,err}.log` |

To EDIT config (add a pattern, change welcome text), the operator needs to do it host-side OR you can edit via the read-write `nanoclaw-data` mount if the config is symlinked there. In the default Tashkent setup the config lives in `plugins/chat-moderator/` which is RO from this container — propose changes to the operator, the human applies.

## Operator action surface

### 1) Status — is the daemon alive and what has it been doing?

```bash
tail -50 /workspace/extra/nanoclaw-logs/chat-moderator.out.log
```

Look for:
- `daemon ready — listening on N discussion groups` → started fine
- `heartbeat: alive` every 30 min → still alive
- `welcomed @X in <group>` → welcome fired
- `DELETED <chat>/<msg> reason="..."` → moderation hit
- `engagement-collector: wrote N rows` → metrics tick

If the most-recent heartbeat is > 90 min old → something's wrong, ask the operator to check launchd.

### 2) Recent moderation actions

```bash
grep DELETED /workspace/extra/nanoclaw-logs/chat-moderator.out.log | tail -20
```

Shows last 20 deletions with reason + message snippet.

### 3) Current spam patterns

```bash
bun -e "const c=require('/workspace/extra/chat-moderator/config.tashkent.json'); console.table(c.spam_patterns.map(p=>({id:p.id,reason:p.reason,sample:p.pattern.slice(0,60)})))"
```

### 4) Engagement — top posts of the last 7 days per channel

```bash
sqlite3 /workspace/extra/chat-moderator/data/engagement.db \
  "SELECT channel_id, message_id, rubric, max(views) AS peak_views, max(reactions) AS peak_reactions
   FROM post_metrics
   WHERE collected_at >= datetime('now','-7 day')
   GROUP BY channel_id, message_id
   ORDER BY peak_views DESC LIMIT 10;"
```

### 5) Engagement growth curve for one post

```bash
sqlite3 /workspace/extra/chat-moderator/data/engagement.db \
  "SELECT collected_at, views, forwards, reactions
   FROM post_metrics
   WHERE channel_id='<chat_id>' AND message_id=<message_id>
   ORDER BY collected_at;"
```

### 6) Add a new spam pattern (propose to operator)

Operator says «удаляй сообщения со словом X». You draft the regex + reason, then:
- Show the operator the JSON snippet to add to `spam_patterns[]` of `config.tashkent.json`
- Suggest a test: «попробуй сейчас отправить тестовое сообщение со словом X в чат, я подтвержу удаление»
- Operator applies the change host-side (or asks you to coordinate the edit if `nanoclaw-data` symlink is in place); restart picks up new patterns
- Restart command (host): `launchctl kickstart -k gui/$(id -u)/com.cpr.chat-moderator`

### 7) Change welcome text

Same procedure — edit `discussion_groups[].welcome_template` in the config, restart the daemon. Use `{mention}` as a placeholder that the daemon replaces with @username or markdown user link.

### 8) Pause / resume moderation for a group

Set `discussion_groups[].moderation.enabled` to `false` → restart. Engagement collector and welcome remain active.

### 9) Why didn't my message get deleted?

Possible reasons:
- Pattern didn't match (run the regex against the text manually with `bun -e "console.log(/PATTERN/.test('...'))"`)
- LLM said "ok" (check log for `llmModerate` lines)
- Daemon was dead at the time of message (check heartbeat in log)

### 10) Why was my message deleted?

Look at the log near the time of deletion — the `DELETED` line includes the matched pattern id OR the LLM reason. Surface this to the operator.

## What you should NOT do

- **Do not** edit the config and restart the daemon without operator's explicit OK — moderation rules affect real human conversation.
- **Do not** delete entries from `engagement.db` — it's an append-only historical record.
- **Do not** bypass moderation by adding the operator's chat_id to a special-case list — operator should be able to test like everyone else.
- **Do not** turn off engagement collection «just to save cost» — its API costs are zero (MTProto getMessages on your own account).

## Editorial line for moderation policy

- **Permissive by default.** When LLM is uncertain → "ok". We err on letting real conversation through.
- **Ruthless against patterns.** Investment-pyramid spam, t.me/+ promo links, mass-DM scripts have zero ambiguity — kill on sight.
- **Secular but tolerant.** Religious campaigning ≠ someone saying «слава Богу» in passing. The pattern should target organized promotion, not personal expression.
- **No political censorship.** Don't drop messages just because they criticize officials or policy. Drop only if they violate the patterns list (spam, advertising, harassment).

## Cost

- Bot API alerts: free
- MTProto userbot: free (your account)
- LLM moderation calls: ~$0.001 per message that passes regex and is ≥ `llm_min_chars`. Low-traffic groups: cents per day. High-traffic (1000+ msgs/day): ~$1/day.
- Engagement collector: free.
