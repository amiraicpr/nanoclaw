# Channel-scanning recipes

Common analysis patterns the userbot enables. Each recipe is a few MCP
tool calls in sequence — the agent decides how to compose them.

## Recipe 1 — Daily news digest from a curated folder

Use `list_channels()` + `get_messages()` with no chat_id (defaults to
the configured Telegram folder, e.g. `NEWS`).

```
1. list_channels()                              # human-readable list of subscribed channels
2. get_messages(hours=24, limit=20)             # all messages from NEWS folder, last 24 h
3. (agent summarises into a digest post)
4. publish_to_channel(channel="my_digest_channel", text=<digest>, schedule_date=<tomorrow 7am>)
```

Setup: create a folder named `NEWS` in the Telegram app (Settings →
Chat Folders), add the source channels to it. The userbot must be a
member of each — `subscribe_to_channel(channel="@some_news")` handles
that.

## Recipe 2 — Competitor tracking with keyword alerts

```
1. search_messages(query="our_brand", hours=72)                   # mentions in NEWS folder
2. search_messages(query="competitor_X", channel_username="industry_news", hours=168)
3. (agent extracts new mentions, dedups against memory)
4. inject_topic_message(thread_id=<alerts>, text=<new mentions>)  # if NanoClaw container-side
```

## Recipe 3 — Forum-mode topic curation

You run a supergroup with topics (a #books topic, a #links topic, a
#voice-notes topic). You want the agent to read each topic separately
and act on what's posted.

```
1. list_forum_topics(channel="-1003766101438")                    # discover topic ids
2. get_messages(chat_id="-1003766101438", limit=50, hours=24)     # everything from last day
3. (agent filters by message_thread_id from the response — or use the bridge,
    which already tags relayed messages with message_thread_id and is_topic_message)
4. For replies: publish_to_channel(channel=..., message_thread_id=<topic>, text=...)
```

If you have the voice-bridge running, the agent doesn't need to poll —
voice messages from forum topics arrive in the inbound queue with
`message_thread_id` already set.

## Recipe 4 — Cross-channel republishing with attribution

```
1. get_messages(channel_username="other_persons_channel", limit=5, hours=12)
2. (agent picks an interesting post)
3. forward_message(
     from_chat="other_persons_channel",
     message_id=<from above>,
     to_chat="my_channel",
     drop_author=False,                  # keep the "Forwarded from" header
     drop_caption=False
   )
```

For ghost-republishing (no "Forwarded from" header):

```
3. forward_message(..., drop_author=True, drop_caption=False)
```

## Recipe 5 — Bulk-download all media from a channel for archival

```
1. list_chat_media(chat_id="-1003766101438", limit=200)
2. (agent loops over the returned message_ids)
3. download_media(
     chat_id="-1003766101438",
     message_id=<each>,
     dest_dir="/workspace/global/wiki/archive",
     filename="<auto>"
   )
```

No 20 MB cap. Telegram caps per-channel storage at 2 TB on free
accounts, more on Premium.

## Recipe 6 — Schedule a week of posts, then review-and-release one-by-one

```
1. for each draft:
     publish_to_channel(channel=..., text=<draft>, schedule_date=<future ISO>)
2. (operator opens Telegram, reviews the Scheduled tab)
3. list_scheduled(channel=...)                       # agent lists the queue
4. For each approved: send_scheduled_now(channel=..., scheduled_id=<id>)
5. For each rejected: delete_scheduled(channel=..., scheduled_id=<id>)
6. For each "needs tweaking":
     edit_scheduled(channel=..., scheduled_id=<id>, new_text=...)
   then send_scheduled_now or reschedule_scheduled
```

This is exactly Mila's content-moderation flow.

## Recipe 7 — DM lead-qualification

```
1. send_dm(username="prospect_handle", text="Здравствуйте, ...")
2. read_dm_history(username="prospect_handle", limit=20)
3. get_user_profile(username="prospect_handle")        # bio, common chats, premium flag
4. (agent decides whether to escalate to a human or self-handle)
```

`get_user_profile` returns common-chats count which is a strong signal
of organic vs spam-net contact.

## Recipe 8 — Discover all the chats a userbot has admin rights in

```
1. list_my_chats(limit=0, only_groups=True)
2. (filter response for is_admin=True)
```

Useful before a bulk-publish operation to confirm where you can post.

## Recipe 9 — Set the avatar of every supergroup in a season-themed batch

```
1. list_my_chats(only_groups=True)
2. (filter for chats with is_admin=True)
3. For each: set_chat_photo(channel=<id>, image_base64=<seasonal_image>)
```

Mila uses this on the 1st of each month — a personalised avatar per
chat that hints at the month's theme. See
`mila-nanoclaw/container/skills/supergroup-avatar-updater` for the
companion skill.

## Recipe 10 — Health check / dashboard

```
1. get_telegram_metrics()
2. (agent renders into a status card)
3. acknowledge or escalate based on error count / latency p99
```

Most useful as part of a daily self-summary or a `/status` slash
command.
