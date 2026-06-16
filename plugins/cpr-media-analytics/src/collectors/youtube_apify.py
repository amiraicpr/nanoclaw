"""YouTube videos collector via Apify (streamers/youtube-scraper).

Keyword-driven YouTube search for monitoring coverage of Tashkent and the
city hokim (Шавкат Умурзаков). For each configured query we run the actor
with `searchQueries=[q]`, sorted newest-first, and ingest the matched
videos into `posts` as source_type='youtube'.

We use `streamers/youtube-scraper` (PAY_PER_EVENT, ~$0.003 per video on the
BRONZE/STARTER tier) — the most-run, most reliable YouTube search actor on
Apify, with native search-query input, `sortingOrder`, `dateFilter` and
`oldestPostDate`. Tested live on "Тошкент Умурзоқов hokim": returns title,
channelName, date (ISO 8601), url, id, viewCount, duration, text
(description).

Config (config.yaml → youtube_apify):
    youtube_apify:
      enabled: true
      queries:
        - "Тошкент хоким Умурзоқов"
        - "Tashkent hokim"
        - "Ташкент хокимият"
      results_per_query: 8
      sorting_order: "date"      # relevance | rating | date | views
      date_filter: "week"        # hour | today | week | month | year (optional)

Authenticates via APIFY_API_KEY in plugin .env.

Videos are written as source_type='youtube', source_name='YT: <query>'.
viewCount stays current across runs via a follow-up UPDATE.
"""
import logging
import os
import time

import httpx
import yaml

from src.storage.database import get_connection, insert_post

logger = logging.getLogger(__name__)

ACTOR = "streamers~youtube-scraper"
ENDPOINT = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items"
RUN_TIMEOUT_SEC = 300


def _load_config() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
    with open(cfg_path) as f:
        return yaml.safe_load(f) or {}


def _scrape_one(query: str, max_results: int, sorting: str, date_filter: str | None, api_key: str) -> list[dict]:
    """One Apify run for one query. Returns the dataset as a list of dicts."""
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "searchQueries": [query],
        "maxResults": max_results,
        "maxResultsShorts": 0,
        "maxResultStreams": 0,
        "sortingOrder": sorting,
    }
    if date_filter:
        body["dateFilter"] = date_filter
    try:
        with httpx.Client(timeout=RUN_TIMEOUT_SEC) as c:
            r = c.post(ENDPOINT, headers=headers, json=body)
        # 200 = data, 201 = run finished with empty dataset / past timeout
        # window. Both are successful; only network/auth errors are non-2xx.
        if r.status_code not in (200, 201):
            logger.error(f"Apify YT '{query}': HTTP {r.status_code} — {r.text[:200]}")
            return []
        items = r.json()
        if not isinstance(items, list):
            logger.error(f"Apify YT '{query}': unexpected response shape: {type(items)}")
            return []
        return items
    except httpx.TimeoutException:
        logger.error(f"Apify YT '{query}': timed out after {RUN_TIMEOUT_SEC}s")
        return []
    except Exception as e:
        logger.error(f"Apify YT '{query}': {type(e).__name__}: {e}")
        return []


def _item_to_post(item: dict, query: str) -> dict | None:
    """Map a streamers/youtube-scraper video dict to our DB row shape.

    Fields: id, title, url, channelName, date (ISO 8601), viewCount,
    duration, text (description), thumbnailUrl.
    """
    video_id = item.get("id")
    url = item.get("url")
    if not video_id and not url:
        return None
    if not video_id:
        video_id = url.rsplit("=", 1)[-1][:40]
    external_id = f"yt_{video_id}"

    title = (item.get("title") or "").strip()
    if not title:
        return None
    description = (item.get("text") or "").strip()
    # Keep title + description as content so the analyzer has full context.
    content = f"{title}\n\n{description}".strip()

    published_at = item.get("date")  # already ISO 8601 with Z
    if isinstance(published_at, str):
        published_at = published_at.replace("Z", "+00:00")

    views_count = item.get("viewCount")

    return {
        "source_type": "youtube",
        "source_name": f"YT: {query}",
        "external_id": external_id,
        "title": title[:150],
        "content": content,
        "url": url or f"https://www.youtube.com/watch?v={video_id}",
        "category": None,
        "image_url": item.get("thumbnailUrl"),
        "published_at": published_at,
        "language": "",
        "author": item.get("channelName"),
        "_views_count": views_count if isinstance(views_count, int) else None,
    }


def _update_views(external_id: str, views_count: int | None) -> None:
    """Refresh views_count on the matching post (every fetched item)."""
    if views_count is None:
        return
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE posts SET views_count = ? WHERE external_id = ?",
            (views_count, external_id),
        )
        conn.commit()
    finally:
        conn.close()


def collect_youtube() -> list[dict]:
    """Run all configured queries, ingest matches, return inserted posts."""
    cfg = _load_config().get("youtube_apify") or {}
    if not cfg.get("enabled"):
        logger.info("youtube_apify: disabled in config, skipping")
        return []

    queries = cfg.get("queries", []) or []
    if not queries:
        logger.info("youtube_apify: no queries configured")
        return []

    api_key = os.environ.get("APIFY_API_KEY", "").strip()
    if not api_key:
        logger.error("youtube_apify: APIFY_API_KEY not set in env")
        return []

    results_per = int(cfg.get("results_per_query", 8))
    sorting = cfg.get("sorting_order", "date")
    date_filter = cfg.get("date_filter") or None
    pause_sec = int(cfg.get("pause_between_queries_sec", 5))

    logger.info(f"youtube_apify: {len(queries)} queries × {results_per} results")

    inserted = []
    for i, q in enumerate(queries):
        t0 = time.monotonic()
        items = _scrape_one(q, results_per, sorting, date_filter, api_key)
        elapsed = time.monotonic() - t0
        added = 0
        for item in items:
            post = _item_to_post(item, q)
            if not post:
                continue
            views_count = post.pop("_views_count", None)
            is_new = insert_post(post)
            _update_views(post["external_id"], views_count)
            if is_new:
                inserted.append(post)
                added += 1
        logger.info(
            f"youtube_apify:   '{q}': fetched {len(items)} → inserted {added} new ({elapsed:.1f}s)"
        )
        if i < len(queries) - 1 and pause_sec > 0:
            time.sleep(pause_sec)

    logger.info(f"youtube_apify: total new posts inserted: {len(inserted)}")
    return inserted
