"""RSS-сборщик институциональных фидов (deals) на базе feedparser.

Каждый фид из config.yaml → rss_sources вставляется как deal через
insert_deal(). Каждый источник в своём try/except + record_source_status.

ПРАВИЛА КОРРЕКТНОСТИ: контент берём verbatim из фида (summary/description),
без интерпретации. Суммы и статусы извлекаются позже на этапе анализа.
"""
import feedparser
import logging

from src.storage.database import insert_deal, record_source_status
from src.collectors.utils import strip_html, parse_date, make_external_id

logger = logging.getLogger(__name__)


def collect_rss_feed(source: dict) -> list[dict]:
    """Собирает новые deals из одного RSS-фида.

    source: dict с полями name, url, language (опц.)
    """
    name = source["name"]
    url = source["url"]
    language = source.get("language", "en")

    logger.info(f"Сбор RSS (finance): {name} ({url})")
    feed = feedparser.parse(url)

    if feed.bozo and not feed.entries:
        logger.error(f"Ошибка парсинга RSS {name}: {feed.bozo_exception}")
        raise RuntimeError(f"feed parse error: {feed.bozo_exception}")

    new_items = []
    for entry in feed.entries:
        link = entry.get("link", entry.get("guid", ""))
        external_id = make_external_id(link or entry.get("id", ""))
        if not external_id:
            continue

        content = entry.get("summary", entry.get("description", ""))
        content = strip_html(content)

        deal = {
            "source_type": "rss",
            "source_name": name,
            "external_id": external_id,
            "title": entry.get("title", ""),
            "content": content,
            "url": link,
            "published_at": parse_date(entry.get("published", "")),
            "language": language,
        }

        if insert_deal(deal):
            new_items.append(deal)
            logger.info(f"  Новый deal [{name}]: {deal['title'][:70]}")

    logger.info(f"  {name}: {len(new_items)} новых из {len(feed.entries)} записей")
    return new_items


def collect_rss(sources: list[dict]) -> list[dict]:
    """Собирает deals со всех RSS-источников. Падение одного фида не валит
    прогон (graceful degradation + record_source_status)."""
    all_new: list[dict] = []
    for source in sources:
        name = source["name"]
        try:
            items = collect_rss_feed(source)
            all_new.extend(items)
            record_source_status(name, True, f"{len(items)} new")
        except Exception as e:
            logger.error(f"Ошибка при сборе {name}: {e}")
            record_source_status(name, False, str(e)[:300])
    return all_new
