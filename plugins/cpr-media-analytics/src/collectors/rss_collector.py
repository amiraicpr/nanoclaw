import feedparser
import logging

from src.storage.database import insert_post
from src.collectors.utils import strip_html, parse_date

logger = logging.getLogger(__name__)


def collect_rss(source: dict) -> list[dict]:
    """Собирает новые посты из RSS-фида.

    source: dict с полями name, url, language
    Возвращает список новых постов.
    """
    name = source["name"]
    url = source["url"]
    language = source.get("language", "")

    logger.info(f"Сбор RSS: {name} ({url})")
    feed = feedparser.parse(url)

    if feed.bozo and not feed.entries:
        logger.error(f"Ошибка парсинга RSS {name}: {feed.bozo_exception}")
        return []

    new_posts = []
    for entry in feed.entries:
        link = entry.get("link", entry.get("guid", ""))
        external_id = link or entry.get("id", "")
        if not external_id:
            continue

        # podrobno.uz: полный текст в yandex:full-text
        content = ""
        if hasattr(entry, "yandex_full-text"):
            content = getattr(entry, "yandex_full-text", "")
        elif "yandex_full-text" in entry:
            content = entry["yandex_full-text"]
        if not content:
            content = entry.get("summary", entry.get("description", ""))
        content = strip_html(content)

        # Изображение из enclosure
        image_url = None
        for enc in entry.get("enclosures", []):
            if enc.get("type", "").startswith("image/"):
                image_url = enc.get("href", enc.get("url"))
                break

        category = None
        if entry.get("tags"):
            category = entry["tags"][0].get("term", "")
        elif entry.get("category"):
            category = entry["category"]

        post = {
            "source_type": "rss",
            "source_name": name,
            "external_id": external_id,
            "title": entry.get("title", ""),
            "content": content,
            "url": link,
            "category": category,
            "image_url": image_url,
            "published_at": parse_date(entry.get("published", "")),
            "language": language,
        }

        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {post['title'][:60]}")

    logger.info(f"  {name}: {len(new_posts)} новых из {len(feed.entries)} записей")
    return new_posts


def collect_all_rss(sources: list[dict]) -> list[dict]:
    """Собирает новости со всех RSS-источников."""
    all_new = []
    for source in sources:
        try:
            new = collect_rss(source)
            all_new.extend(new)
        except Exception as e:
            logger.error(f"Ошибка при сборе {source['name']}: {e}")
    return all_new
