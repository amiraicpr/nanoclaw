"""Web-скрейпер на базе Crawl4AI — все сайты включая заблокированные."""
import asyncio
import re
import logging
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

from src.storage.database import insert_post
from src.collectors.utils import strip_html, TZ_TASHKENT

logger = logging.getLogger(__name__)

# Общий инстанс конфигурации
BROWSER_CONFIG = BrowserConfig(
    headless=True,
    verbose=False,
    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)


async def crawl_page(crawler: AsyncWebCrawler, url: str) -> dict | None:
    """Загружает страницу через Crawl4AI, возвращает {html, markdown, links, metadata}."""
    try:
        config = CrawlerRunConfig(
            wait_until="domcontentloaded",
            page_timeout=30000,
        )
        result = await crawler.arun(url=url, config=config)
        if not result or result.status_code >= 400:
            logger.warning(f"  {url}: HTTP {result.status_code if result else '?'}")
            return None

        return {
            "html": result.html or "",
            "markdown": result.markdown.raw_markdown if result.markdown else "",
            "links": result.links or {},
            "soup": BeautifulSoup(result.html or "", "html.parser"),
            "url": str(result.url) if result.url else url,
        }
    except Exception as e:
        logger.error(f"  Crawl ошибка {url}: {e}")
        return None


def extract_meta(soup: BeautifulSoup) -> dict:
    """Извлекает author, views, og:image, article:published_time из HTML."""
    meta = {}

    # Автор
    author_tag = soup.find("meta", {"name": "author"})
    if author_tag:
        meta["author"] = author_tag.get("content", "").strip()
    if not meta.get("author"):
        for cls in ["author", "byline", "article-author"]:
            tag = soup.find(class_=re.compile(cls, re.I))
            if tag:
                meta["author"] = tag.get_text(strip=True)[:100]
                break

    # Изображение
    og_image = soup.find("meta", property="og:image")
    if og_image:
        meta["image_url"] = og_image.get("content")

    # Дата
    og_time = soup.find("meta", property="article:published_time")
    if og_time:
        meta["published_at"] = og_time.get("content")

    # Просмотры (ищем числа рядом с "view", "просмотр", "ko'rish")
    for tag in soup.find_all(class_=re.compile(r"view|eye|seen", re.I)):
        text = tag.get_text(strip=True)
        nums = re.findall(r"\d+", text)
        if nums:
            meta["views_count"] = int(nums[0])
            break

    return meta


# --- gazeta.uz ---

async def scrape_gazeta(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    base_url = source.get("url", "https://gazeta.uz/ru/")
    language = source.get("language", "ru")

    page = await crawl_page(crawler, base_url)
    if not page:
        return []

    # Ссылки на статьи
    article_pattern = re.compile(r"/(ru|oz|en)/\d{4}/\d{2}/\d{2}/[\w-]+/")
    links = set()
    for a in page["soup"].find_all("a", href=True):
        href = a["href"]
        if article_pattern.search(href):
            links.add(urljoin(base_url, href))

    logger.info(f"  gazeta.uz: найдено {len(links)} ссылок")

    new_posts = []
    for url in list(links)[:30]:
        art = await crawl_page(crawler, url)
        if not art:
            continue

        soup = art["soup"]
        title_tag = soup.find("h1")
        if not title_tag:
            continue
        title = title_tag.get_text(strip=True)

        paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]
        content = "\n".join(paragraphs)

        meta = extract_meta(soup)

        # Категория
        category = None
        cat_pattern = re.compile(r"/(ru|oz|en)/(politics|economy|society|culture|sport|world)/")
        for a in soup.find_all("a", href=True):
            if cat_pattern.search(a["href"]):
                category = a.get_text(strip=True)
                break

        # Дата из URL
        date_match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
        published_at = meta.get("published_at")
        if not published_at and date_match:
            y, m, d = date_match.groups()
            published_at = datetime(int(y), int(m), int(d), tzinfo=TZ_TASHKENT).isoformat()

        post = {
            "source_type": "web",
            "source_name": "gazeta.uz",
            "external_id": url,
            "title": title,
            "content": content,
            "url": url,
            "category": category,
            "image_url": meta.get("image_url"),
            "published_at": published_at,
            "language": language,
            "author": meta.get("author"),
            "views_count": meta.get("views_count"),
        }
        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {title[:60]}")

    logger.info(f"  gazeta.uz: {len(new_posts)} новых из {len(links)}")
    return new_posts


# --- qalampir.uz ---

async def scrape_qalampir(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    base_url = source.get("url", "https://qalampir.uz")
    language = source.get("language", "uz")

    page = await crawl_page(crawler, base_url)
    if not page:
        return []

    links = set()
    for a in page["soup"].find_all("a", href=True):
        href = a["href"]
        if "/news/" in href and re.search(r"-\d+$", href):
            links.add(urljoin(base_url, href))

    logger.info(f"  qalampir.uz: найдено {len(links)} ссылок")

    new_posts = []
    for url in list(links)[:30]:
        art = await crawl_page(crawler, url)
        if not art:
            continue

        soup = art["soup"]
        title_tag = soup.find("h1")
        if not title_tag:
            continue
        title = title_tag.get_text(strip=True)

        content_div = soup.find(class_="content-main")
        if content_div:
            content = strip_html(content_div.get_text(separator="\n"))
        else:
            paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]
            content = "\n".join(paragraphs)

        meta = extract_meta(soup)

        category = None
        for a in soup.find_all("a", href=True):
            if "/cat/" in a["href"] or "/section/" in a["href"]:
                category = a.get_text(strip=True)
                break

        published_at = meta.get("published_at") or datetime.now(TZ_TASHKENT).isoformat()

        post = {
            "source_type": "web",
            "source_name": "qalampir.uz",
            "external_id": url,
            "title": title,
            "content": content,
            "url": url,
            "category": category,
            "image_url": meta.get("image_url"),
            "published_at": published_at,
            "language": language,
            "author": meta.get("author"),
            "views_count": meta.get("views_count"),
        }
        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {title[:60]}")

    logger.info(f"  qalampir.uz: {len(new_posts)} новых из {len(links)}")
    return new_posts


# --- daryo.uz ---

async def scrape_daryo(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    base_url = source.get("url", "https://daryo.uz/ru")
    language = source.get("language", "uz")

    page = await crawl_page(crawler, base_url)
    if not page:
        return []

    links = set()
    # daryo.uz статьи: /ru/YYYY/MM/DD/slug
    daryo_article_re = re.compile(r"/ru/\d{4}/\d{2}/\d{2}/[\w-]+")
    for a in page["soup"].find_all("a", href=True):
        href = a["href"]
        if daryo_article_re.search(href):
            links.add(urljoin(base_url, href))

    logger.info(f"  daryo.uz: найдено {len(links)} ссылок")

    new_posts = []
    for url in list(links)[:20]:
        art = await crawl_page(crawler, url)
        if not art:
            continue

        soup = art["soup"]
        title_tag = soup.find("h1")
        if not title_tag:
            continue
        title = title_tag.get_text(strip=True)
        if not title or len(title) < 5:
            continue

        paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]
        content = "\n".join(paragraphs)
        if not content:
            continue

        meta = extract_meta(soup)
        published_at = meta.get("published_at")
        if not published_at:
            time_tag = soup.find("time")
            if time_tag and time_tag.get("datetime"):
                published_at = time_tag["datetime"]
        if not published_at:
            published_at = datetime.now(TZ_TASHKENT).isoformat()

        post = {
            "source_type": "web",
            "source_name": "daryo.uz",
            "external_id": url,
            "title": title,
            "content": content,
            "url": url,
            "category": None,
            "image_url": meta.get("image_url"),
            "published_at": published_at,
            "language": language,
            "author": meta.get("author"),
            "views_count": meta.get("views_count"),
        }
        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {title[:60]}")

    logger.info(f"  daryo.uz: {len(new_posts)} новых из {len(links)}")
    return new_posts


# --- anhor.uz (заблокированный, JS-рендеринг) ---

async def scrape_anhor(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    base_url = source.get("url", "https://anhor.uz")
    language = source.get("language", "ru")

    page = await crawl_page(crawler, base_url, )
    if not page:
        logger.warning("  anhor.uz: не удалось загрузить (403/блокировка)")
        return []

    # Ищем ссылки на статьи
    links = set()
    for a in page["soup"].find_all("a", href=True):
        href = a["href"]
        full = urljoin(base_url, href)
        if full.startswith(base_url) and len(href) > 5 and href not in ["/", "/about", "/contacts"]:
            links.add(full)

    logger.info(f"  anhor.uz: найдено {len(links)} ссылок")

    new_posts = []
    for url in list(links)[:15]:
        art = await crawl_page(crawler, url, )
        if not art:
            continue

        soup = art["soup"]
        title_tag = soup.find("h1")
        if not title_tag:
            continue
        title = title_tag.get_text(strip=True)
        if not title or len(title) < 5:
            continue

        content = art["markdown"][:3000] if art["markdown"] else ""
        if not content:
            paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]
            content = "\n".join(paragraphs)

        meta = extract_meta(soup)

        post = {
            "source_type": "web",
            "source_name": "anhor.uz",
            "external_id": url,
            "title": title,
            "content": content,
            "url": url,
            "category": None,
            "image_url": meta.get("image_url"),
            "published_at": meta.get("published_at") or datetime.now(TZ_TASHKENT).isoformat(),
            "language": language,
            "author": meta.get("author"),
            "views_count": meta.get("views_count"),
        }
        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {title[:60]}")

    logger.info(f"  anhor.uz: {len(new_posts)} новых")
    return new_posts


# --- troll.uz (заблокированный, JS-рендеринг) ---

async def scrape_troll(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    base_url = source.get("url", "https://troll.uz")
    language = source.get("language", "ru")

    page = await crawl_page(crawler, base_url, )
    if not page:
        logger.warning("  troll.uz: не удалось загрузить (402/блокировка)")
        return []

    links = set()
    for a in page["soup"].find_all("a", href=True):
        href = a["href"]
        full = urljoin(base_url, href)
        if full.startswith(base_url) and len(href) > 5:
            links.add(full)

    logger.info(f"  troll.uz: найдено {len(links)} ссылок")

    new_posts = []
    for url in list(links)[:15]:
        art = await crawl_page(crawler, url, )
        if not art:
            continue

        soup = art["soup"]
        title_tag = soup.find("h1")
        if not title_tag:
            continue
        title = title_tag.get_text(strip=True)
        if not title or len(title) < 5:
            continue

        content = art["markdown"][:3000] if art["markdown"] else ""
        if not content:
            paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 20]
            content = "\n".join(paragraphs)

        meta = extract_meta(soup)

        post = {
            "source_type": "web",
            "source_name": "troll.uz",
            "external_id": url,
            "title": title,
            "content": content,
            "url": url,
            "category": None,
            "image_url": meta.get("image_url"),
            "published_at": meta.get("published_at") or datetime.now(TZ_TASHKENT).isoformat(),
            "language": language,
            "author": meta.get("author"),
            "views_count": meta.get("views_count"),
        }
        if insert_post(post):
            new_posts.append(post)
            logger.info(f"  Новый: {title[:60]}")

    logger.info(f"  troll.uz: {len(new_posts)} новых")
    return new_posts


# --- Общий интерфейс ---

SCRAPERS = {
    "gazeta.uz": scrape_gazeta,
    "qalampir.uz": scrape_qalampir,
    "daryo.uz": scrape_daryo,
    "anhor.uz": scrape_anhor,
}


async def collect_all_web_async(sources: list[dict]) -> list[dict]:
    """Собирает новости со всех web-источников через Crawl4AI."""
    all_new = []
    async with AsyncWebCrawler(config=BROWSER_CONFIG) as crawler:
        for source in sources:
            fn = SCRAPERS.get(source["name"])
            if not fn:
                logger.warning(f"Нет скрейпера для {source['name']}")
                continue
            try:
                new = await fn(crawler, source)
                all_new.extend(new)
            except Exception as e:
                logger.error(f"Ошибка скрейпинга {source['name']}: {e}")
    return all_new


def collect_all_web(sources: list[dict]) -> list[dict]:
    """Синхронная обёртка."""
    return asyncio.run(collect_all_web_async(sources))
