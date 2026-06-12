"""Facebook Groups collector via Apify.

Crawls public posts from a configured list of Facebook *groups* (as opposed
to keyword search). Groups give much higher signal-to-noise for monitoring
Tashkent civic issues (`@potrebitel_uz`, district-complaint groups, etc.)
than keyword search across all of Facebook.

Actor choice is config-driven — Facebook gates most group content behind
login, so the actor typically needs Facebook session cookies (`c_user`,
`xs`, and friends). Default is `apify/facebook-groups-scraper` but any
groups-scraping actor with a compatible JSON input/output can be swapped in
via `actor_id` in config.

Config (config.yaml → facebook_groups_apify):
    facebook_groups_apify:
      enabled: true
      actor_id: "apify~facebook-groups-scraper"
      group_urls:
        - "https://www.facebook.com/groups/potrebitel.uz/"
        - "https://www.facebook.com/groups/123456/"
      max_posts_per_group: 20
      lookback_days: 3
      # Either reference cookies via env var (preferred, keeps cookies
      # out of git), or paste them inline as a list of cookie dicts.
      cookies_env: "FB_SESSION_COOKIES_JSON"   # JSON string in env
      # cookies: [{"name":"c_user","value":"...","domain":".facebook.com"}, ...]
      # Extra input fields passed verbatim to the actor — lets us add
      # actor-specific params (resultsLimit, proxyConfiguration, etc.)
      # without touching code.
      extra_input: {}

Authenticates via APIFY_API_KEY in plugin .env.

Posts are written as source_type='facebook' with source_name='FB group: <name>'.
On success comments_count and shares_count are filled when the actor
returns them, and (if `save_top_comments: true`) top-level comments land in
the `comments` table.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx
import yaml

from src.storage.database import insert_comment, insert_post, get_connection

logger = logging.getLogger(__name__)

DEFAULT_ACTOR = "apify~facebook-groups-scraper"
RUN_TIMEOUT_SEC = 360


def _load_config() -> dict:
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
    with open(cfg_path) as f:
        return yaml.safe_load(f) or {}


def _resolve_cookies(cfg: dict) -> list[dict] | None:
    """Pull cookies from env var (preferred) or inline config."""
    env_name = cfg.get("cookies_env")
    if env_name:
        raw = os.environ.get(env_name, "").strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return parsed
                logger.error(f"facebook_groups_apify: {env_name} is not a JSON list")
            except json.JSONDecodeError as e:
                logger.error(f"facebook_groups_apify: {env_name} not valid JSON: {e}")
    inline = cfg.get("cookies")
    if isinstance(inline, list) and inline:
        return inline
    return None


def _run_actor(actor_id: str, input_body: dict, api_key: str) -> list[dict]:
    """Run actor synchronously and return its dataset items."""
    endpoint = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=RUN_TIMEOUT_SEC) as c:
            r = c.post(endpoint, headers=headers, json=input_body)
        if r.status_code not in (200, 201):
            logger.error(f"Apify {actor_id}: HTTP {r.status_code} — {r.text[:300]}")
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


def _ts_to_iso(ts: Any) -> str | None:
    """Best-effort ISO timestamp from heterogeneous actor outputs."""
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).isoformat()
        except ValueError:
            return None
    if isinstance(ts, (int, float)):
        if ts > 10_000_000_000:  # ms
            return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat()
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return None


def _group_label(url: str) -> str:
    """Derive a stable short label from a group URL.

    `https://www.facebook.com/groups/potrebitel.uz/` -> 'potrebitel.uz'
    `https://www.facebook.com/groups/123456789/` -> '123456789'
    """
    try:
        tail = url.rstrip("/").rsplit("/groups/", 1)[1]
        return tail.split("/", 1)[0]
    except IndexError:
        return url[:60]


def _item_to_post(item: dict, group_label: str) -> dict | None:
    """Best-effort normalization across actor schemas.

    Different group-scraper actors emit slightly different field names. We
    accept the common variants — postId/post_id/id, message/text/content,
    timestamp/publishedAt/time/created_time, etc.
    """
    text = (
        item.get("message")
        or item.get("text")
        or item.get("content")
        or ""
    )
    text = text.strip()
    if len(text) < 10:
        return None

    post_id = (
        item.get("post_id")
        or item.get("postId")
        or item.get("id")
        or item.get("postUrl")
        or item.get("url")
    )
    if not post_id:
        return None
    external_id = f"fbg_{post_id}".replace("/", "_")[:120]

    ts = (
        item.get("timestamp")
        or item.get("publishedAt")
        or item.get("time")
        or item.get("created_time")
        or item.get("date")
    )
    published_at = _ts_to_iso(ts)

    title = text.split("\n", 1)[0][:150]

    raw_author = (
        item.get("author")
        or item.get("user")
        or item.get("authorName")
        or item.get("user_name")
    )
    if isinstance(raw_author, dict):
        author = raw_author.get("name") or raw_author.get("id") or None
    elif raw_author:
        author = str(raw_author)
    else:
        author = None

    def _first_int(keys: list[str]) -> int | None:
        # `comments`/`shares` are sometimes ints (count) and sometimes lists
        # (full thread). Only accept int variants here; the list form is
        # picked up separately for top-comment extraction.
        for k in keys:
            v = item.get(k)
            if isinstance(v, int):
                return v
            if isinstance(v, str) and v.isdigit():
                return int(v)
        return None

    comments_count = _first_int(["comments_count", "commentsCount", "comments"])
    shares_count = _first_int(["shares_count", "sharesCount", "reshare_count", "shares"])

    raw_comments = item.get("topComments") or item.get("top_comments")
    # Some actors put the full comments array under `comments` itself.
    if not raw_comments and isinstance(item.get("comments"), list):
        raw_comments = item.get("comments")

    return {
        "source_type": "facebook",
        "source_name": f"FB group: {group_label}",
        "external_id": external_id,
        "title": title,
        "content": text,
        "url": item.get("url") or item.get("postUrl"),
        "category": None,
        "image_url": None,
        "published_at": published_at,
        "language": "",
        "author": author,
        "_comments_count": comments_count,
        "_shares_count": shares_count,
        "_top_comments": raw_comments or [],
    }


def _update_engagement_for_external(external_id: str, comments_count: int | None, shares_count: int | None) -> int | None:
    """Set comments_count/shares_count on the row matching external_id.

    Returns the row's post id (so callers can attach comments), or None if
    no row was found.
    """
    if comments_count is None and shares_count is None:
        # Still resolve the post id for top-comment ingestion below.
        pass
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id FROM posts WHERE external_id = ?",
            (external_id,),
        ).fetchone()
        if not row:
            return None
        post_id = row["id"]
        sets, params = [], []
        if comments_count is not None:
            sets.append("comments_count = ?")
            params.append(int(comments_count))
        if shares_count is not None:
            sets.append("shares_count = ?")
            params.append(int(shares_count))
        if sets:
            params.append(post_id)
            conn.execute(
                f"UPDATE posts SET {', '.join(sets)} WHERE id = ?",
                params,
            )
            conn.commit()
        return post_id
    finally:
        conn.close()


def _save_top_comments(post_id: int, post_url: str | None, raw_comments: list, group_label: str) -> int:
    """Insert top-level comments returned by the actor. Returns count inserted."""
    if not raw_comments:
        return 0
    inserted = 0
    for c in raw_comments[:50]:  # safety cap per post
        if not isinstance(c, dict):
            continue
        content = (c.get("text") or c.get("message") or c.get("content") or "").strip()
        if not content:
            continue
        cid = c.get("id") or c.get("comment_id") or c.get("commentId")
        if not cid:
            continue
        author = c.get("author") or c.get("user") or c.get("authorName")
        if isinstance(author, dict):
            author = author.get("name")
        ts = c.get("time") or c.get("timestamp") or c.get("date") or c.get("publishedAt")
        published_at = _ts_to_iso(ts)

        ok = insert_comment({
            "post_id": post_id,
            "external_id": f"fbg_c_{cid}",
            "author": str(author) if author else None,
            "content": content,
            "published_at": published_at,
            "source_name": f"FB group: {group_label}",
            "source_url": post_url,
            "post_url": post_url,
            "likes": int(c.get("likes") or c.get("reactionCount") or 0),
            "is_reply": False,
        })
        if ok:
            inserted += 1
    return inserted


def collect_facebook_groups() -> list[dict]:
    """Run all configured group URLs, ingest matches, return inserted posts."""
    cfg = _load_config().get("facebook_groups_apify") or {}
    if not cfg.get("enabled"):
        logger.info("facebook_groups_apify: disabled in config, skipping")
        return []

    group_urls: list[str] = cfg.get("group_urls", [])
    if not group_urls:
        logger.info("facebook_groups_apify: no group_urls configured")
        return []

    api_key = os.environ.get("APIFY_API_KEY", "").strip()
    if not api_key:
        logger.error("facebook_groups_apify: APIFY_API_KEY not set in env")
        return []

    actor_id = cfg.get("actor_id", DEFAULT_ACTOR)
    max_posts = int(cfg.get("max_posts_per_group", 20))
    pause_sec = int(cfg.get("pause_between_groups_sec", 8))
    save_comments = bool(cfg.get("save_top_comments", False))
    extra_input = cfg.get("extra_input") or {}

    cookies = _resolve_cookies(cfg)
    if not cookies:
        logger.warning(
            "facebook_groups_apify: no cookies provided — FB groups may return empty results"
        )

    logger.info(
        f"facebook_groups_apify: actor={actor_id} groups={len(group_urls)} "
        f"max_posts={max_posts} cookies={'yes' if cookies else 'no'}"
    )

    inserted_total: list[dict] = []
    comments_total = 0

    for i, url in enumerate(group_urls):
        label = _group_label(url)
        t0 = time.monotonic()
        # `apify/facebook-groups-scraper` shape — most groups actors accept
        # either `startUrls` (list of {url}) or `groupUrls` (list of strings).
        # We send both for compatibility; unknown keys get ignored by the
        # actor's validator.
        input_body: dict[str, Any] = {
            "startUrls": [{"url": url}],
            "groupUrls": [url],
            "maxPostsPerGroup": max_posts,
            "maxPosts": max_posts,
            "resultsLimit": max_posts,
        }
        if cookies:
            input_body["cookies"] = cookies
        input_body.update(extra_input)

        items = _run_actor(actor_id, input_body, api_key)
        elapsed = time.monotonic() - t0

        added = 0
        for item in items:
            post = _item_to_post(item, label)
            if not post:
                continue
            comments_count = post.pop("_comments_count", None)
            shares_count = post.pop("_shares_count", None)
            top_comments = post.pop("_top_comments", []) or []

            is_new = insert_post(post)
            post_id = _update_engagement_for_external(
                post["external_id"], comments_count, shares_count
            )
            if is_new:
                inserted_total.append(post)
                added += 1

            if save_comments and post_id and top_comments:
                comments_total += _save_top_comments(
                    post_id, post.get("url"), top_comments, label
                )

        logger.info(
            f"facebook_groups_apify:   '{label}': fetched {len(items)} → "
            f"inserted {added} new ({elapsed:.1f}s)"
        )

        if i < len(group_urls) - 1 and pause_sec > 0:
            time.sleep(pause_sec)

    logger.info(
        f"facebook_groups_apify: total new posts: {len(inserted_total)} "
        f"top-comments: {comments_total}"
    )
    return inserted_total
