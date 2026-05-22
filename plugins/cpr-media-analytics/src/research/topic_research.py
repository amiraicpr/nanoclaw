"""Оркестратор research: поиск → загрузка → добавление в БД."""
import asyncio
import json
import logging
import re
from datetime import datetime
from urllib.parse import urlparse

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from bs4 import BeautifulSoup

from src.research.search_providers import search_all
from src.storage.database import insert_post, get_connection
from src.collectors.utils import TZ_TASHKENT, strip_html

logger = logging.getLogger(__name__)

BROWSER_CONFIG = BrowserConfig(
    headless=True,
    verbose=False,
    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)


def url_exists_in_db(url: str) -> bool:
    """Проверяет есть ли URL уже в базе."""
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM posts WHERE external_id = ? OR url = ? LIMIT 1",
        (url, url),
    ).fetchone()
    conn.close()
    return row is not None


async def fetch_article(crawler: AsyncWebCrawler, url: str, snippet: str = "") -> dict | None:
    """Загружает статью через Crawl4AI, возвращает dict в формате insert_post."""
    try:
        config = CrawlerRunConfig(
            wait_until="domcontentloaded",
            page_timeout=25000,
        )
        result = await crawler.arun(url=url, config=config)
        if not result or result.status_code >= 400:
            logger.warning(f"  {url}: HTTP {result.status_code if result else '?'}")
            return None
        html = result.html or ""
        markdown = result.markdown.raw_markdown if result.markdown else ""
    except Exception as e:
        logger.warning(f"  Ошибка загрузки {url}: {e}")
        return None

    soup = BeautifulSoup(html, "html.parser")

    # Заголовок
    title_tag = soup.find("h1") or soup.find("title")
    title = title_tag.get_text(strip=True) if title_tag else ""
    if not title:
        og_title = soup.find("meta", property="og:title")
        if og_title:
            title = og_title.get("content", "")
    if not title or len(title) < 5:
        return None

    # Контент
    paragraphs = [
        p.get_text(strip=True) for p in soup.find_all("p")
        if len(p.get_text(strip=True)) > 20
    ]
    content = "\n".join(paragraphs)
    if not content or len(content) < 100:
        # Пробуем markdown
        content = markdown[:3000] if markdown else snippet

    # Автор
    author = None
    author_meta = soup.find("meta", {"name": "author"})
    if author_meta:
        author = author_meta.get("content", "").strip()[:100]

    # Изображение
    image_url = None
    og_image = soup.find("meta", property="og:image")
    if og_image:
        image_url = og_image.get("content")

    # Дата
    published_at = None
    og_time = soup.find("meta", property="article:published_time")
    if og_time:
        published_at = og_time.get("content")
    if not published_at:
        time_tag = soup.find("time")
        if time_tag and time_tag.get("datetime"):
            published_at = time_tag["datetime"]
    if not published_at:
        # Fallback: вытаскиваем YYYY/MM/DD из URL — почти все новостники
        # Узбекистана используют такой паттерн в путях
        # (gazeta.uz/ru/2026/03/12/, kun.uz/ru/news/2026/03/12/, daryo.uz/ru/2026/...).
        # Это критично для research-инжеста: иначе старые статьи получают
        # published_at=now() и засоряют дневной отчёт.
        m = re.search(r"/(\d{4})/(\d{2})/(\d{2})(?:/|$)", url)
        if m:
            y, mo, d = m.groups()
            try:
                published_at = datetime(int(y), int(mo), int(d), tzinfo=TZ_TASHKENT).isoformat()
            except ValueError:
                pass
    if not published_at:
        # Последний fallback — момент инжеста. Используется только если ни meta,
        # ни <time>, ни URL-паттерн не дали даты.
        published_at = datetime.now(TZ_TASHKENT).isoformat()

    # Источник = домен
    domain = urlparse(url).netloc.replace("www.", "")

    return {
        "source_type": "research",
        "source_name": domain,
        "external_id": url,
        "title": title,
        "content": content,
        "url": url,
        "category": None,
        "image_url": image_url,
        "published_at": published_at,
        "language": "ru",
        "author": author,
        "views_count": None,
    }


async def fetch_and_ingest_async(urls: list[str], snippets: dict[str, str] | None = None) -> list[dict]:
    """Загружает статьи и добавляет в БД. Возвращает список новых постов."""
    if not urls:
        return []
    snippets = snippets or {}

    # Фильтруем те что уже в базе
    new_urls = [u for u in urls if not url_exists_in_db(u)]
    if not new_urls:
        logger.info("Все найденные URL уже в базе")
        return []

    logger.info(f"Загрузка {len(new_urls)} новых статей...")
    new_posts = []
    async with AsyncWebCrawler(config=BROWSER_CONFIG) as crawler:
        for url in new_urls:
            post = await fetch_article(crawler, url, snippets.get(url, ""))
            if post and insert_post(post):
                new_posts.append(post)
                logger.info(f"  + {post['source_name']}: {post['title'][:70]}")

    logger.info(f"Добавлено новых: {len(new_posts)}")
    return new_posts


def fetch_and_ingest(urls: list[str], snippets: dict[str, str] | None = None) -> list[dict]:
    """Синхронная обёртка."""
    return asyncio.run(fetch_and_ingest_async(urls, snippets))


def research_topic(query: str, limit: int = 20) -> dict:
    """Делает research: поиск → дедуп → возвращает структурированные результаты."""
    logger.info(f"=== RESEARCH: {query} ===")

    # 1. Поиск
    search_results = search_all(query, limit_per_provider=limit)

    # 2. Извлекаем ключевые слова из заголовков и snippets
    keywords = _extract_keywords(search_results)

    return {
        "query": query,
        "results": search_results,
        "urls": [r["url"] for r in search_results],
        "keywords": keywords,
    }


def _extract_keywords(results: list[dict]) -> list[str]:
    """Извлекает ключевые слова из заголовков и snippets.
    Простой подход без LLM — частотный анализ.
    """
    if not results:
        return []

    stop_words = {
        "и", "в", "на", "по", "с", "за", "из", "о", "от", "к", "не", "что", "это", "как", "для",
        "который", "которая", "которые", "его", "её", "их", "а", "но", "или", "же", "бы", "то",
        "новости", "сайт", "читать", "фото", "видео", "подробно", "можно", "будет", "было",
        "the", "a", "of", "in", "on", "at", "to", "for", "and", "or", "is", "are",
    }

    word_freq: dict[str, int] = {}
    for r in results:
        text = f"{r.get('title', '')} {r.get('snippet', '')}".lower()
        text = re.sub(r"[^\w\s]", " ", text)
        for word in text.split():
            if len(word) < 4 or word in stop_words or word.isdigit():
                continue
            word_freq[word] = word_freq.get(word, 0) + 1

    # Топ-15 самых частых
    top = sorted(word_freq.items(), key=lambda x: -x[1])[:15]
    return [w for w, _ in top]
