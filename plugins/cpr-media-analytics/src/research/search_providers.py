"""Поисковые провайдеры: DuckDuckGo, Yandex."""
import logging
import asyncio
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "ru,uz;q=0.9,en;q=0.8",
}

# Домены которые обычно блокируют скрейпинг или не являются новостными
BLACKLIST_DOMAINS = {
    "facebook.com", "instagram.com", "twitter.com", "x.com",
    "youtube.com", "tiktok.com", "t.me",
    "duckduckgo.com", "google.com", "yandex.ru", "bing.com",
}


def _clean_url(url: str) -> str | None:
    """Очищает URL от mirror/www префиксов, возвращает None для невалидных."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower().replace("www.", "")
        if any(bl in domain for bl in BLACKLIST_DOMAINS):
            return None
        return url
    except Exception:
        return None


def search_duckduckgo(query: str, limit: int = 20) -> list[dict]:
    """Поиск через DuckDuckGo HTML API.

    Возвращает [{"url", "title", "snippet", "source": "ddg"}, ...]
    """
    logger.info(f"DDG search: {query}")
    try:
        resp = httpx.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers=HEADERS,
            timeout=20,
            follow_redirects=True,
        )
        resp.raise_for_status()
    except Exception as e:
        logger.error(f"DDG request failed: {e}")
        return []

    soup = BeautifulSoup(resp.text, "html.parser")
    results = []
    seen_urls = set()

    for result_div in soup.select(".result")[:limit * 2]:
        title_link = result_div.select_one(".result__title a")
        if not title_link:
            continue
        url = _clean_url(title_link.get("href", ""))
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)

        title = title_link.get_text(strip=True)
        snippet_tag = result_div.select_one(".result__snippet")
        snippet = snippet_tag.get_text(strip=True) if snippet_tag else ""

        results.append({
            "url": url,
            "title": title,
            "snippet": snippet,
            "source": "ddg",
        })
        if len(results) >= limit:
            break

    logger.info(f"DDG: {len(results)} результатов")
    return results


async def search_yandex_async(query: str, limit: int = 10) -> list[dict]:
    """Поиск через Yandex с использованием Crawl4AI headless.
    Может не пройти SmartCAPTCHA — в этом случае возвращает [].
    """
    logger.info(f"Yandex search: {query}")
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
        from urllib.parse import quote

        browser_config = BrowserConfig(
            headless=True,
            verbose=False,
            user_agent=HEADERS["User-Agent"],
        )
        run_config = CrawlerRunConfig(
            wait_until="domcontentloaded",
            page_timeout=20000,
        )
        url = f"https://yandex.com/search/?text={quote(query)}"
        async with AsyncWebCrawler(config=browser_config) as crawler:
            result = await crawler.arun(url=url, config=run_config)
            if not result or result.status_code >= 400:
                return []
            html = result.html or ""
    except Exception as e:
        logger.warning(f"Yandex failed: {e}")
        return []

    # Проверка на CAPTCHA
    if "SmartCaptcha" in html or "showcaptcha" in html or "captcha" in html.lower()[:5000]:
        logger.warning("Yandex: CAPTCHA detected, skipping")
        return []

    soup = BeautifulSoup(html, "html.parser")
    results = []
    seen = set()

    # Yandex результаты обычно в .serp-item или .organic
    for item in soup.select(".organic, .serp-item, .Organic")[:limit * 2]:
        link = item.select_one("a.organic__url, a.Link, h2 a")
        if not link:
            continue
        url = _clean_url(link.get("href", ""))
        if not url or url in seen:
            continue
        seen.add(url)

        title = link.get_text(strip=True)
        snippet_tag = item.select_one(".organic__text, .OrganicText, .text-container")
        snippet = snippet_tag.get_text(strip=True) if snippet_tag else ""

        results.append({
            "url": url,
            "title": title,
            "snippet": snippet,
            "source": "yandex",
        })
        if len(results) >= limit:
            break

    logger.info(f"Yandex: {len(results)} результатов")
    return results


def search_yandex(query: str, limit: int = 10) -> list[dict]:
    """Синхронная обёртка."""
    try:
        return asyncio.run(search_yandex_async(query, limit))
    except RuntimeError:
        # Если уже в async контексте
        return []


def search_all(query: str, limit_per_provider: int = 15) -> list[dict]:
    """Ищет везде и возвращает дедуплицированный список."""
    ddg_results = search_duckduckgo(query, limit=limit_per_provider)
    yandex_results = search_yandex(query, limit=limit_per_provider)

    merged = {}
    for r in ddg_results + yandex_results:
        url = r["url"]
        if url not in merged:
            merged[url] = r
        else:
            # Объединяем источники
            existing = merged[url]
            existing["source"] = f"{existing['source']},{r['source']}"

    return list(merged.values())
