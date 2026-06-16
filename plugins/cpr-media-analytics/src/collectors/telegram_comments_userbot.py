"""Telegram channel-post *comment* collector via the NanoClaw userbot.

Companion to `telegram_collector_userbot.py` (which collects channel POSTS).
Channels with a linked discussion group expose per-post comment threads; this
module pulls them via the userbot TypeScript helper `collect-comments-for-cpr.ts`
(raw MTProto `messages.getReplies`) and writes each comment into the `comments`
table in the standard format — so `comments_analysis.py` can score them
(sentiment / complaints / officials / districts) just like site comments.

Mapping: the TS helper emits `post_external_id` = `tg_<chatId>_<msgId>`, which
is exactly `posts.external_id` for a Telegram post. We look up the local post
id and attach the comment. Comments on posts we don't have (older than the
post-collection window) are skipped.

Contract: `~/nanoclaw/plugins/telegram-userbot/scripts/collect-comments-for-cpr.ts`.
"""
import json
import logging
import os
import subprocess
from pathlib import Path

from src.storage.database import get_connection, insert_comment, update_comments_stats

logger = logging.getLogger(__name__)

NANOCLAW_DIR = Path(os.environ.get("NANOCLAW_DIR", os.path.expanduser("~/nanoclaw")))
SCRIPT = NANOCLAW_DIR / "plugins" / "telegram-userbot" / "scripts" / "collect-comments-for-cpr.ts"


def _post_ids_by_external() -> dict[str, int]:
    """Map posts.external_id -> posts.id for Telegram posts (one cheap scan)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, external_id FROM posts WHERE source_type = 'telegram'"
        ).fetchall()
        return {r["external_id"]: r["id"] for r in rows}
    finally:
        conn.close()


def collect_all_telegram_comments(
    channels: list[dict],
    limit: int = 30,
    max_comments: int = 50,
    max_age_days: int = 3,
) -> dict:
    """Run the userbot comment helper, map comments to posts, insert them."""
    if not SCRIPT.exists():
        logger.error(f"Telegram comment helper not found: {SCRIPT}")
        return {"posts": 0, "comments": 0}

    payload = json.dumps(channels)
    logger.info(f"Userbot comments: {len(channels)} channels via {SCRIPT}")
    try:
        result = subprocess.run(
            ["pnpm", "exec", "tsx", str(SCRIPT),
             "--limit", str(limit),
             "--max-comments", str(max_comments),
             "--max-age-days", str(max_age_days)],
            input=payload,
            capture_output=True,
            text=True,
            cwd=str(NANOCLAW_DIR),
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.error("Userbot comments timed out after 600s")
        return {"posts": 0, "comments": 0}
    except Exception as e:
        logger.error(f"Userbot comments failed to spawn: {e}")
        return {"posts": 0, "comments": 0}

    for line in (result.stderr or "").splitlines():
        if line.strip():
            logger.info(line)

    if result.returncode != 0:
        logger.error(f"Userbot comments exited with code {result.returncode}")
        return {"posts": 0, "comments": 0}

    try:
        items = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        logger.error(f"Userbot comments: invalid JSON ({e}), first 200: {result.stdout[:200]!r}")
        return {"posts": 0, "comments": 0}

    post_map = _post_ids_by_external()
    inserted = 0
    touched_posts: set[int] = set()
    skipped_no_post = 0

    for it in items:
        post_id = post_map.get(it.get("post_external_id"))
        if not post_id:
            skipped_no_post += 1
            continue
        ok = insert_comment({
            "post_id": post_id,
            "external_id": f"tgc_{it['post_external_id']}_{it['comment_id']}",
            "author": it.get("author"),
            "content": it.get("text"),
            "published_at": it.get("date"),
            "source_name": it.get("channel_name"),
            "source_url": (
                f"https://t.me/{it['channel_username']}/{it['post_external_id'].rsplit('_', 1)[-1]}"
                if it.get("channel_username") else None
            ),
            "post_url": None,
            "likes": int(it.get("likes") or 0),
            "is_reply": bool(it.get("is_reply")),
        })
        if ok:
            inserted += 1
            touched_posts.add(post_id)

    # Refresh the comment count on each touched post (full sentiment is filled
    # later by comments_analysis.analyze_all_comments).
    conn = get_connection()
    try:
        for pid in touched_posts:
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM comments WHERE post_id = ?", (pid,)
            ).fetchone()["n"]
            update_comments_stats(pid, n, "pending")
    finally:
        conn.close()

    logger.info(
        f"Telegram comments: inserted {inserted} new across {len(touched_posts)} posts "
        f"({skipped_no_post} comments had no local post, skipped)"
    )
    return {"posts": len(touched_posts), "comments": inserted}
