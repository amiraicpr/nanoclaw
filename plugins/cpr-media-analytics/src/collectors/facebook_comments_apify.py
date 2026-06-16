"""Facebook *comment text* collector via Apify (apify/facebook-comments-scraper).

The existing FB collectors (`facebook_apify.py`, `facebook_groups_apify.py`)
store the *count* of comments on a post (`posts.comments_count`) but not the
comment text itself — except the groups crawler, which only yields the handful
of `topComments` the post-scraper happened to return.

This collector closes that gap: it takes Facebook posts we already have in the
DB (source_type='facebook') that carry a meaningful comment count, and pulls
their actual comment threads via `apify/facebook-comments-scraper`, writing
each comment into the `comments` table in the standard format. That makes FB
comments available to `comments_analysis.py` (sentiment / complaints / officials
/ districts) exactly like gazeta.uz site comments.

Cost note: this actor is pay-per-result (~$0.003/comment + a small per-run init
fee). Cost is bounded by `results_per_post` × `max_posts_per_run`. With the
defaults below (30 × 15 ≈ 450 comments/run, once a day) that is roughly
$1.5-2/mo — keep the limits small.

Config (config.yaml → facebook_comments_apify):
    facebook_comments_apify:
      enabled: false
      actor_id: "apify~facebook-comments-scraper"
      results_per_post: 30        # comments fetched per post
      max_posts_per_run: 15       # how many FB posts to enrich per run (cost cap)
      min_comments_count: 10      # only enrich posts with at least this many comments
      lookback_days: 7            # only consider posts published within N days
      include_nested: false       # also fetch replies-to-comments
      pause_between_posts_sec: 5

Authenticates via APIFY_API_KEY in plugin .env.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import yaml

from src.storage.database import get_connection, insert_comment, update_comments_stats

logger = logging.getLogger(__name__)

DEFAULT_ACTOR = "apify~facebook-comments-scraper"
RUN_TIMEOUT_SEC = 300


def _load_config() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
    with open(cfg_path) as f:
        return yaml.safe_load(f) or {}


def _ts_to_iso(ts: Any) -> str | None:
    """Best-effort ISO timestamp from heterogeneous actor outputs."""
    if isinstance(ts, str):
        s = ts.strip()
        if not s:
            return None
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).isoformat()
        except ValueError:
            return s  # keep raw string; analysis doesn't depend on parseability
    if isinstance(ts, (int, float)):
        if ts > 10_000_000_000:  # ms
            return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat()
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return None


def _run_actor(actor_id: str, input_body: dict, api_key: str) -> list[dict]:
    endpoint = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=RUN_TIMEOUT_SEC) as c:
            r = c.post(endpoint, headers=headers, json=input_body)
        if r.status_code not in (200, 201):
            logger.error(f"Apify {actor_id}: HTTP {r.status_code} — {r.text[:200]}")
            return []
        items = r.json()
        if not isinstance(items, list):
            logger.error(f"Apify {actor_id}: unexpected response: {type(items)}")
            return []
        return items
    except httpx.TimeoutException:
        logger.error(f"Apify {actor_id}: timed out after {RUN_TIMEOUT_SEC}s")
        return []
    except Exception as e:
        logger.error(f"Apify {actor_id}: {type(e).__name__}: {e}")
        return []


def _select_posts(min_comments: int, lookback_days: int, limit: int) -> list[dict]:
    """FB posts worth enriching: enough comments, recent, not yet scraped.

    "Not yet scraped" = no rows in `comments` reference this post id. This keeps
    re-runs cheap (we never re-pay for a post we already pulled).
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT p.id, p.external_id, p.title, p.url, p.source_name,
                      p.comments_count
               FROM posts p
               WHERE p.source_type = 'facebook'
                 AND p.url IS NOT NULL AND p.url != ''
                 AND p.comments_count >= ?
                 AND (p.published_at IS NULL OR p.published_at >= ?)
                 AND NOT EXISTS (SELECT 1 FROM comments c WHERE c.post_id = p.id)
               ORDER BY p.comments_count DESC
               LIMIT ?""",
            (min_comments, cutoff, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _emit_comment(c: dict, post: dict, depth: int) -> dict | None:
    """Map a scraper comment dict to our `comments` row shape."""
    if not isinstance(c, dict):
        return None
    content = (c.get("text") or c.get("commentText") or "").strip()
    if not content:
        return None
    cid = c.get("commentId") or c.get("id") or c.get("feedbackId")
    if not cid:
        return None
    author = c.get("profileName") or c.get("name") or c.get("author")
    return {
        "post_id": post["id"],
        "external_id": f"fbc_{cid}",
        "author": str(author) if author else None,
        "content": content,
        "published_at": _ts_to_iso(c.get("date") or c.get("timestamp")),
        "source_name": post.get("source_name"),
        "source_url": c.get("commentUrl") or post.get("url"),
        "post_url": post.get("url"),
        "likes": int(c.get("likesCount") or 0),
        "is_reply": depth > 0,
    }


def _ingest_post_comments(post: dict, items: list[dict], include_nested: bool) -> int:
    inserted = 0
    for item in items:
        row = _emit_comment(item, post, depth=0)
        if row and insert_comment(row):
            inserted += 1
        if include_nested:
            for reply in item.get("comments") or []:
                rrow = _emit_comment(reply, post, depth=1)
                if rrow and insert_comment(rrow):
                    inserted += 1
    return inserted


def collect_facebook_comments() -> dict:
    """Enrich recent high-engagement FB posts with their comment threads."""
    cfg = _load_config().get("facebook_comments_apify") or {}
    if not cfg.get("enabled"):
        logger.info("facebook_comments_apify: disabled in config, skipping")
        return {"posts": 0, "comments": 0}

    api_key = os.environ.get("APIFY_API_KEY", "").strip()
    if not api_key:
        logger.error("facebook_comments_apify: APIFY_API_KEY not set in env")
        return {"posts": 0, "comments": 0}

    actor_id = cfg.get("actor_id", DEFAULT_ACTOR)
    results_per_post = int(cfg.get("results_per_post", 30))
    max_posts = int(cfg.get("max_posts_per_run", 15))
    min_comments = int(cfg.get("min_comments_count", 10))
    lookback_days = int(cfg.get("lookback_days", 7))
    include_nested = bool(cfg.get("include_nested", False))
    pause_sec = int(cfg.get("pause_between_posts_sec", 5))

    posts = _select_posts(min_comments, lookback_days, max_posts)
    if not posts:
        logger.info("facebook_comments_apify: no posts to enrich")
        return {"posts": 0, "comments": 0}

    logger.info(
        f"facebook_comments_apify: actor={actor_id} posts={len(posts)} "
        f"results_per_post={results_per_post} nested={include_nested}"
    )

    total_comments = 0
    for i, post in enumerate(posts):
        body = {
            "startUrls": [{"url": post["url"]}],
            "resultsLimit": results_per_post,
            "includeNestedComments": include_nested,
            "viewOption": "RANKED_UNFILTERED",
        }
        t0 = time.monotonic()
        items = _run_actor(actor_id, body, api_key)
        added = _ingest_post_comments(post, items, include_nested)
        total_comments += added
        # Keep posts.comments_sentiment/count summary roughly fresh; full
        # sentiment is filled later by comments_analysis.analyze_all_comments.
        if added:
            update_comments_stats(post["id"], post.get("comments_count") or added, "pending")
        logger.info(
            f"facebook_comments_apify:   post {post['id']} "
            f"({(post.get('title') or '')[:40]!r}): fetched {len(items)} → "
            f"inserted {added} ({time.monotonic() - t0:.1f}s)"
        )
        if i < len(posts) - 1 and pause_sec > 0:
            time.sleep(pause_sec)

    logger.info(
        f"facebook_comments_apify: total comments inserted: {total_comments} "
        f"across {len(posts)} posts"
    )
    return {"posts": len(posts), "comments": total_comments}
