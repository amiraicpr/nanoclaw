"""Instagram posts collector via Apify (apify/instagram-scraper).

Instagram has no global full-text post search, so monitoring is done by
target: public **hashtags** (#toshkent, #tashkent, #ташкент …) and public
**profiles** (official hokimiyat / news accounts). For each target we hand
the actor a direct Instagram URL and ask for `resultsType=posts`:

    hashtag  → https://www.instagram.com/explore/tags/<tag>/
    profile  → https://www.instagram.com/<handle>/

We use the official `apify/instagram-scraper` (PAY_PER_EVENT, ~$0.0023 per
result on the BRONZE/STARTER tier) — it is the cheapest, most-run and most
reliable actor that covers hashtags AND profiles in one input, and it
supports `onlyPostsNewerThan` for date-bounded daily runs. Tested live on
#toshkent: returns post type, shortCode, ownerUsername, timestamp, url,
caption, likesCount, commentsCount, displayUrl.

Note: hashtag streams have a low signal/noise ratio (ads, real-estate,
study promos) — the downstream AI analysis (`hokimiyat_related`) is what
filters them; this collector only ingests.

Config (config.yaml → instagram_apify):
    instagram_apify:
      enabled: true
      hashtags:
        - "toshkent"
        - "tashkent"
        - "ташкент"
      profiles:
        - "toshkent_hokimligi"     # official account (handle without @)
      results_per_target: 8
      lookback_days: 2
      pause_between_targets_sec: 5

Authenticates via APIFY_API_KEY in plugin .env.

Posts are written as source_type='instagram', source_name='IG: #tag' /
'IG: @handle'. comments_count and views_count (reels) stay current across
runs via a follow-up UPDATE, same as facebook_apify.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import yaml

from src.storage.database import get_connection, insert_post

logger = logging.getLogger(__name__)

ACTOR = "apify~instagram-scraper"
ENDPOINT = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items"
RUN_TIMEOUT_SEC = 300


def _load_config() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
    with open(cfg_path) as f:
        return yaml.safe_load(f) or {}


def _target_url(target: str, kind: str) -> str:
    t = target.strip().lstrip("#@").strip("/")
    if kind == "hashtag":
        return f"https://www.instagram.com/explore/tags/{t}/"
    return f"https://www.instagram.com/{t}/"


def _scrape_one(url: str, max_posts: int, newer_than: str | None, api_key: str) -> list[dict]:
    """One Apify run for one target URL. Returns the dataset as a list of dicts."""
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "directUrls": [url],
        "resultsType": "posts",
        "resultsLimit": max_posts,
    }
    if newer_than:
        body["onlyPostsNewerThan"] = newer_than
    try:
        with httpx.Client(timeout=RUN_TIMEOUT_SEC) as c:
            r = c.post(ENDPOINT, headers=headers, json=body)
        # 200 = data, 201 = run finished with empty dataset / past timeout
        # window. Both are successful runs; only network/auth errors are non-2xx.
        if r.status_code not in (200, 201):
            logger.error(f"Apify IG '{url}': HTTP {r.status_code} — {r.text[:200]}")
            return []
        items = r.json()
        if not isinstance(items, list):
            logger.error(f"Apify IG '{url}': unexpected response shape: {type(items)}")
            return []
        return items
    except httpx.TimeoutException:
        logger.error(f"Apify IG '{url}': timed out after {RUN_TIMEOUT_SEC}s")
        return []
    except Exception as e:
        logger.error(f"Apify IG '{url}': {type(e).__name__}: {e}")
        return []


def _item_to_post(item: dict, source_name: str) -> dict | None:
    """Map an apify/instagram-scraper post dict to our DB row shape.

    Fields: type, shortCode, id, ownerUsername, timestamp (ISO 8601 Z),
    url, caption, likesCount, commentsCount, videoViewCount/videoPlayCount,
    displayUrl.
    """
    # Skip the hashtag/profile landing object the actor sometimes emits
    # (it has no shortCode and no caption).
    short_code = item.get("shortCode")
    if not short_code:
        return None

    text = (item.get("caption") or "").strip()
    external_id = f"ig_{short_code}"

    ts = item.get("timestamp")
    published_at = None
    if isinstance(ts, str) and ts:
        published_at = ts.replace("Z", "+00:00")
    elif isinstance(ts, (int, float)):
        published_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    title = (text.split("\n", 1)[0][:150] or f"Instagram {item.get('type', 'post')}")

    comments_count = item.get("commentsCount")
    views_count = item.get("videoViewCount") or item.get("videoPlayCount")

    return {
        "source_type": "instagram",
        "source_name": source_name,
        "external_id": external_id,
        "title": title,
        "content": text,
        "url": item.get("url") or f"https://www.instagram.com/p/{short_code}/",
        "category": None,
        "image_url": item.get("displayUrl"),
        "published_at": published_at,
        "language": "",
        "author": item.get("ownerUsername"),
        "_comments_count": comments_count if isinstance(comments_count, int) else None,
        "_views_count": views_count if isinstance(views_count, int) else None,
    }


def _update_engagement(external_id: str, comments_count: int | None, views_count: int | None) -> None:
    """Refresh comments_count / views_count on the matching post.

    Called for every fetched item (not just new ones) so engagement metrics
    stay current across daily collections.
    """
    if comments_count is None and views_count is None:
        return
    conn = get_connection()
    try:
        sets, params = [], []
        if comments_count is not None:
            sets.append("comments_count = ?")
            params.append(comments_count)
        if views_count is not None:
            sets.append("views_count = ?")
            params.append(views_count)
        params.append(external_id)
        conn.execute(f"UPDATE posts SET {', '.join(sets)} WHERE external_id = ?", params)
        conn.commit()
    finally:
        conn.close()


def collect_instagram() -> list[dict]:
    """Run all configured hashtags + profiles, ingest matches, return inserted."""
    cfg = _load_config().get("instagram_apify") or {}
    if not cfg.get("enabled"):
        logger.info("instagram_apify: disabled in config, skipping")
        return []

    hashtags = cfg.get("hashtags", []) or []
    profiles = cfg.get("profiles", []) or []
    if not hashtags and not profiles:
        logger.info("instagram_apify: no hashtags/profiles configured")
        return []

    api_key = os.environ.get("APIFY_API_KEY", "").strip()
    if not api_key:
        logger.error("instagram_apify: APIFY_API_KEY not set in env")
        return []

    results_per = int(cfg.get("results_per_target", 8))
    pause_sec = int(cfg.get("pause_between_targets_sec", 5))
    lookback_days = int(cfg.get("lookback_days", 2))
    newer_than = None
    if lookback_days > 0:
        newer_than = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    targets = [(h, "hashtag", f"IG: #{str(h).lstrip('#')}") for h in hashtags]
    targets += [(p, "profile", f"IG: @{str(p).lstrip('@')}") for p in profiles]

    logger.info(f"instagram_apify: {len(targets)} targets × {results_per} results")

    inserted = []
    for i, (target, kind, source_name) in enumerate(targets):
        url = _target_url(target, kind)
        t0 = time.monotonic()
        items = _scrape_one(url, results_per, newer_than, api_key)
        elapsed = time.monotonic() - t0
        added = 0
        for item in items:
            post = _item_to_post(item, source_name)
            if not post:
                continue
            comments_count = post.pop("_comments_count", None)
            views_count = post.pop("_views_count", None)
            is_new = insert_post(post)
            _update_engagement(post["external_id"], comments_count, views_count)
            if is_new:
                inserted.append(post)
                added += 1
        logger.info(
            f"instagram_apify:   '{source_name}': fetched {len(items)} → inserted {added} new ({elapsed:.1f}s)"
        )
        if i < len(targets) - 1 and pause_sec > 0:
            time.sleep(pause_sec)

    logger.info(f"instagram_apify: total new posts inserted: {len(inserted)}")
    return inserted
