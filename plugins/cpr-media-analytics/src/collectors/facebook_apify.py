"""Facebook posts collector via Apify (danek/facebook-search-ppr).

Search Facebook for public posts matching one or more keyword queries and
ingest the matches into `posts` as source_type='facebook'. Designed for
keyword-driven monitoring (хокимият, снос, экология…) rather than crawling
specific groups — search costs ~$0.0026 per result + ~$0.0025 init, far
cheaper than monthly subscriptions to flat-priced actors.

Tried scraper_one/facebook-posts-search first but its proxy pool gets
throttled by Facebook after a handful of consecutive requests (returns
empty datasets but still charges init fee). danek/facebook-search-ppr
has been more reliable in our testing.

Config (config.yaml → facebook_apify):
    facebook_apify:
      enabled: true
      queries:
        - "хокимият Ташкент"
        - "снос Чиланзар"
        - ...
      results_per_query: 10
      lookback_days: 2

Authenticates via APIFY_API_KEY in plugin .env.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import yaml

from src.storage.database import get_connection, insert_post

logger = logging.getLogger(__name__)

ACTOR = "danek~facebook-search-ppr"
ENDPOINT = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items"
RUN_TIMEOUT_SEC = 240


def _load_config() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
    with open(cfg_path) as f:
        return yaml.safe_load(f) or {}


def _scrape_one(query: str, max_posts: int, api_key: str) -> list[dict]:
    """One Apify run for one query. Returns the dataset as a list of dicts."""
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "query": query,
        "search_type": "posts",
        "max_posts": max_posts,
        "recent_posts": True,
    }
    try:
        with httpx.Client(timeout=RUN_TIMEOUT_SEC) as c:
            r = c.post(ENDPOINT, headers=headers, json=body)
        # Apify returns 200 when run completes with data, 201 when run
        # completes but the dataset is empty (or finishes after the timeout
        # window). Both indicate a successful run; only network/auth
        # errors get a non-2xx.
        if r.status_code not in (200, 201):
            logger.error(f"Apify '{query}': HTTP {r.status_code} — {r.text[:200]}")
            return []
        items = r.json()
        if not isinstance(items, list):
            logger.error(f"Apify '{query}': unexpected response shape: {type(items)}")
            return []
        return items
    except httpx.TimeoutException:
        logger.error(f"Apify '{query}': timed out after {RUN_TIMEOUT_SEC}s")
        return []
    except Exception as e:
        logger.error(f"Apify '{query}': {type(e).__name__}: {e}")
        return []


def _item_to_post(item: dict, query: str) -> dict | None:
    """Map a danek FB post dict to our DB row shape.

    danek fields: post_id, type, url, message, timestamp (seconds),
    comments_count, reactions_count, reshare_count, author (nested dict
    with name, id, url, profile_picture_url).
    """
    text = (item.get("message") or "").strip()
    if len(text) < 10:
        return None

    post_id = item.get("post_id")
    if not post_id:
        url = item.get("url") or ""
        if not url:
            return None
        post_id = url.rsplit("/", 1)[-1][:80] or str(hash(url))
    external_id = f"fb_{post_id}"

    # danek returns Unix seconds (10 digits); guard against ms (13 digits).
    ts = item.get("timestamp")
    if isinstance(ts, (int, float)) and ts > 10_000_000_000:
        published_at = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat()
    elif isinstance(ts, (int, float)):
        published_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    else:
        published_at = None

    title = text.split("\n", 1)[0][:150]

    raw_author = item.get("author") or {}
    if isinstance(raw_author, dict):
        author = raw_author.get("name") or raw_author.get("id") or None
    else:
        author = str(raw_author) if raw_author else None

    comments_count = item.get("comments_count")
    shares_count = item.get("reshare_count")

    return {
        "source_type": "facebook",
        "source_name": f"FB: {query}",
        "external_id": external_id,
        "title": title,
        "content": text,
        "url": item.get("url"),
        "category": None,
        "image_url": None,
        "published_at": published_at,
        "language": "",
        "author": author,
        # Carried separately and applied via a follow-up UPDATE — insert_post
        # ignores unknown keys, but we strip these before passing through.
        "_comments_count": comments_count if isinstance(comments_count, int) else None,
        "_shares_count": shares_count if isinstance(shares_count, int) else None,
    }


def _update_engagement(external_id: str, comments_count: int | None, shares_count: int | None) -> None:
    """Refresh comments_count / shares_count on the post matching external_id.

    Called for every fetched item (not just new ones) so engagement metrics
    stay current across daily collections.
    """
    if comments_count is None and shares_count is None:
        return
    conn = get_connection()
    try:
        sets, params = [], []
        if comments_count is not None:
            sets.append("comments_count = ?")
            params.append(comments_count)
        if shares_count is not None:
            sets.append("shares_count = ?")
            params.append(shares_count)
        params.append(external_id)
        conn.execute(
            f"UPDATE posts SET {', '.join(sets)} WHERE external_id = ?",
            params,
        )
        conn.commit()
    finally:
        conn.close()


def collect_facebook() -> list[dict]:
    """Run all configured queries, ingest matches, return inserted posts."""
    cfg = _load_config().get("facebook_apify") or {}
    if not cfg.get("enabled"):
        logger.info("facebook_apify: disabled in config, skipping")
        return []

    queries = cfg.get("queries", [])
    if not queries:
        logger.info("facebook_apify: no queries configured")
        return []

    api_key = os.environ.get("APIFY_API_KEY", "").strip()
    if not api_key:
        logger.error("facebook_apify: APIFY_API_KEY not set in env")
        return []

    results_per = int(cfg.get("results_per_query", 10))
    pause_sec = int(cfg.get("pause_between_queries_sec", 8))

    logger.info(
        f"facebook_apify: {len(queries)} queries × {results_per} results"
    )

    inserted = []
    for i, q in enumerate(queries):
        t0 = time.monotonic()
        items = _scrape_one(q, results_per, api_key)
        elapsed = time.monotonic() - t0
        added = 0
        for item in items:
            post = _item_to_post(item, q)
            if not post:
                continue
            comments_count = post.pop("_comments_count", None)
            shares_count = post.pop("_shares_count", None)
            is_new = insert_post(post)
            _update_engagement(post["external_id"], comments_count, shares_count)
            if is_new:
                inserted.append(post)
                added += 1
        logger.info(
            f"facebook_apify:   '{q}': fetched {len(items)} → inserted {added} new ({elapsed:.1f}s)"
        )
        # Inter-query pause: FB tightens its rate limit on consecutive
        # requests from the actor's proxy pool. Empirically ~5-10s between
        # queries keeps the success rate up without ballooning total time.
        if i < len(queries) - 1 and pause_sec > 0:
            time.sleep(pause_sec)

    logger.info(f"facebook_apify: total new posts inserted: {len(inserted)}")
    return inserted
