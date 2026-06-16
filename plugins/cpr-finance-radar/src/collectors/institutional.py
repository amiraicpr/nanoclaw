"""Институциональные сборщики (tier A, deals) на базе Crawl4AI + BeautifulSoup.

Каждый источник = отдельная функция, возвращающая list[dict] с ключами
контракта коллектора:
    source_type="web", source_name=<источник>, external_id=hash(url),
    title, content, url, published_at, language="en".

collect_institutional() прогоняет все источники, каждый в своём try/except,
вставляет каждую запись через insert_deal() и фиксирует здоровье источника
через record_source_status(name, ok, note) — graceful degradation: падение
одного источника не валит весь прогон.

ПРАВИЛА КОРРЕКТНОСТИ (финансовый уровень):
- Извлекаем ТОЛЬКО то, что есть в тексте страницы. Никаких домыслов/прогнозов.
- Заголовок и контент — verbatim из листинга/страницы. Суммы и статусы
  извлекаются позже на этапе анализа (categorize) с обязательным
  evidence_snippet. Здесь мы только собираем сырой текст-первоисточник.
"""
import asyncio
import html as html_module
import re
import logging
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

from src.storage.database import insert_deal, record_source_status
from src.collectors.utils import (
    strip_html, parse_date, parse_date_flexible, make_external_id, TZ_TASHKENT,
)
from datetime import datetime

logger = logging.getLogger(__name__)

# Сколько ссылок-проектов брать с одного источника за прогон.
MAX_ITEMS_PER_SOURCE = 25

# User-Agent для прямых HTTP-запросов (httpx) к API/HTML источникам.
HTTP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HTTP_TIMEOUT = 30.0

BROWSER_CONFIG = BrowserConfig(
    headless=True,
    verbose=False,
    user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)


async def crawl_page(crawler: AsyncWebCrawler, url: str) -> dict | None:
    """Загружает страницу через Crawl4AI → {html, markdown, links, soup, url}."""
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


def _extract_published(soup: BeautifulSoup) -> str | None:
    """Достаёт дату публикации из meta/time без выдумывания."""
    og_time = soup.find("meta", property="article:published_time")
    if og_time and og_time.get("content"):
        return parse_date_flexible(og_time["content"]) or og_time["content"]
    time_tag = soup.find("time")
    if time_tag:
        if time_tag.get("datetime"):
            return parse_date_flexible(time_tag["datetime"]) or time_tag["datetime"]
        txt = time_tag.get_text(strip=True)
        if txt:
            return parse_date_flexible(txt)
    return None


def _listing_links(soup: BeautifulSoup, base_url: str, pattern: re.Pattern | None) -> list[tuple[str, str]]:
    """Собирает (url, title) из листинга.

    Если pattern задан и что-то нашёл — используем его. Иначе fallback:
    берём все <a> с непустым текстом в пределах того же хоста (резильентность
    к смене вёрстки).
    """
    base_host = urlparse(base_url).netloc
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    if pattern is not None:
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if pattern.search(href):
                full = urljoin(base_url, href)
                if full in seen:
                    continue
                seen.add(full)
                title = a.get_text(strip=True)
                out.append((full, title))
        if out:
            return out

    # Fallback: любые внутренние ссылки с осмысленным текстом.
    for a in soup.find_all("a", href=True):
        href = a["href"]
        full = urljoin(base_url, href)
        if urlparse(full).netloc != base_host:
            continue
        title = a.get_text(strip=True)
        if len(title) < 12:
            continue
        if full in seen:
            continue
        seen.add(full)
        out.append((full, title))
    return out


def _make_deal(source_name: str, url: str, title: str, content: str,
               published_at: str | None,
               amount_value: float | None = None,
               amount_currency: str | None = None) -> dict:
    """Создаёт запись сделки. amount_value/amount_currency — ДЕТЕРМИНИРОВАННАЯ
    сумма из структурного поля источника (абсолютные единицы, НЕ «в млн»). Если
    задана, она пишется на insert и НЕ перетирается AI-категоризатором — числа
    из надёжных API не должны зависеть от того, как модель прочитает текст.
    Для источников без структурной суммы оставляем None → её извлечёт AI."""
    d = {
        "source_type": "web",
        "source_name": source_name,
        "external_id": make_external_id(url),
        "title": title or "",
        "content": content or "",
        "url": url,
        "published_at": published_at,
        "language": "en",
    }
    if amount_value is not None:
        d["amount_value"] = amount_value
        d["amount_currency"] = amount_currency or "USD"
    return d


async def _generic_listing_scrape(
    crawler: AsyncWebCrawler,
    source: dict,
    link_pattern: re.Pattern | None,
    must_match_keywords: list[str] | None = None,
) -> list[dict]:
    """Универсальный листинг-скрейпер для институциональных страниц.

    Парсит листинг в (url, title), затем — где возможно — открывает каждую
    карточку и берёт текст. Заголовок-первоисточник пишется verbatim.
    must_match_keywords (если задан) фильтрует по тексту страницы/заголовка —
    например на 'uzbekistan'.
    """
    base_url = source["url"]
    name = source["name"]

    page = await crawl_page(crawler, base_url)
    if not page:
        return []

    links = _listing_links(page["soup"], base_url, link_pattern)
    logger.info(f"  {name}: найдено {len(links)} ссылок")

    items: list[dict] = []
    kw = [k.lower() for k in (must_match_keywords or [])]

    for url, list_title in links[:MAX_ITEMS_PER_SOURCE]:
        art = await crawl_page(crawler, url)
        if not art:
            continue
        soup = art["soup"]

        h1 = soup.find("h1")
        title = (h1.get_text(strip=True) if h1 else "") or list_title
        if not title or len(title) < 5:
            continue

        # Контент: markdown (чистый) либо абзацы.
        content = (art["markdown"] or "")[:4000]
        if not content:
            paragraphs = [
                p.get_text(strip=True)
                for p in soup.find_all("p")
                if len(p.get_text(strip=True)) > 20
            ]
            content = "\n".join(paragraphs)

        # Фильтр на Узбекистан (где это требуется) — по тексту страницы.
        if kw:
            haystack = f"{title}\n{content}".lower()
            if not any(k in haystack for k in kw):
                continue

        published_at = _extract_published(soup)
        items.append(_make_deal(name, url, title, content, published_at))

    return items


# --- IFC project disclosures (официальный OData API, фильтр Uzbekistan) ---

# POST к публичному IFC disclosure search (тот же webapi, что у WB; без auth).
# Тело — OData-фильтр по Country_Description. Ответ: {"@odata.count":N,"value":[]}.
IFC_API_URL = "https://webapi.worldbank.org/aemsite/ifc-disclosure-search"
IFC_SELECT = (
    "Project_Id,Project_Number,Project_Name,Type_Description,Status_Description,"
    "Disclosed_Date,Country_Description,Project_Description"
)
IFC_PAGE = 50   # top на запрос
IFC_MAX = 50    # потолок свежих записей (первая загрузка не разрастается)


def _ifc_collect_sync(name: str) -> list[dict]:
    """Тянет UZ-раскрытия IFC через OData API (POST). Дедуп по Project_Number."""
    items: list[dict] = []
    seen: set[str] = set()
    headers = {"Content-Type": "application/json", "User-Agent": HTTP_UA}
    with httpx.Client(timeout=HTTP_TIMEOUT, headers=headers) as client:
        skip = 0
        while len(items) < IFC_MAX:
            body = {
                "filter": "Country_Description eq 'Uzbekistan'",
                "orderby": "Disclosed_Date desc",
                "top": IFC_PAGE,
                "skip": skip,
                "count": True,
                "select": IFC_SELECT,
            }
            resp = client.post(IFC_API_URL, json=body)
            resp.raise_for_status()
            data = resp.json()
            rows = data.get("value") or []
            if not rows:
                break
            for r in rows:
                pnum = str(r.get("Project_Number") or "").strip()
                pid = str(r.get("Project_Id") or "").strip()
                title = (r.get("Project_Name") or "").strip()
                if not title:
                    continue
                dedup_key = pnum or pid
                if dedup_key and dedup_key in seen:
                    continue
                if dedup_key:
                    seen.add(dedup_key)
                url = ("https://disclosures.ifc.org/project-detail?id=" + pid
                       if pid else IFC_API_URL)
                published_at = parse_date_flexible(r.get("Disclosed_Date") or "")
                parts = [title]
                if pnum:
                    parts.append(f"Project number: {pnum}")
                typ = (r.get("Type_Description") or "").strip()
                if typ:
                    parts.append(f"Type: {typ}")
                status = (r.get("Status_Description") or "").strip()
                if status:
                    parts.append(f"Status: {status}")
                desc = (r.get("Project_Description") or "").strip()
                if desc:
                    parts.append(desc)
                content = "\n".join(parts)[:4000]
                items.append(_make_deal(name, url, title, content, published_at))
                if len(items) >= IFC_MAX:
                    break
            total = data.get("@odata.count")
            skip += IFC_PAGE
            if total is not None and skip >= total:
                break
    return items[:IFC_MAX]


async def scrape_ifc(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """IFC — официальный OData disclosure API (tier 1), фильтр Uzbekistan."""
    name = source["name"]
    items = await asyncio.to_thread(_ifc_collect_sync, name)
    logger.info(f"  {name}: API вернул {len(items)} раскрытий (UZ)")
    return items


# --- ADB projects Uzbekistan (публичный SearchStax-индекс сайта ADB) ---

# GET к публичному поисковому индексу ADB (SearchStax). Токен — ПУБЛИЧНЫЙ
# токен сайт-поиска самого ADB (не наш секрет), хардкод допустим. Поля ответа
# — одноэлементные массивы, берём [0].
ADB_API_URL = ("https://searchcloud-1-ap-southeast-1.searchstax.com/"
               "29847/projects-7308/emselect")
ADB_TOKEN = "Token ca0cca43bae37ad95a46eb8e86c35fc0c5a0174d"
ADB_PAGE = 100
ADB_MAX = 60   # потолок свежих проектов (избегаем огромного бэклога)


def _adb_one(v):
    """Поле ADB — одноэлементный массив либо скаляр; берём первое значение."""
    if isinstance(v, list):
        return v[0] if v else None
    return v


def _adb_collect_sync(name: str) -> list[dict]:
    """Тянет UZ-проекты ADB через публичный SearchStax-индекс, сорт по дате."""
    items: list[dict] = []
    seen: set[str] = set()
    headers = {"Authorization": ADB_TOKEN, "User-Agent": HTTP_UA}
    with httpx.Client(timeout=HTTP_TIMEOUT, headers=headers) as client:
        start = 0
        while len(items) < ADB_MAX:
            params = {
                "q": "*",
                "fq": "sm_fct_country:Uzbekistan",
                "sort": "ds_date_board desc",
                "wt": "json",
                "rows": ADB_PAGE,
                "start": start,
            }
            resp = client.get(ADB_API_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
            docs = (data.get("response") or {}).get("docs") or []
            if not docs:
                break
            for d in docs:
                title = (_adb_one(d.get("tm_X3b_en_title")) or "").strip()
                rel = _adb_one(d.get("ss_url")) or ""
                if not title or not rel:
                    continue
                url = "https://www.adb.org" + rel if rel.startswith("/") else rel
                if url in seen:
                    continue
                seen.add(url)
                published_at = parse_date_flexible(_adb_one(d.get("ds_date_board")) or "")
                parts = [title]
                status = (_adb_one(d.get("ss_status")) or "").strip()
                if status:
                    parts.append(f"Status: {status}")
                sector = (_adb_one(d.get("sm_fct_sector")) or "")
                if sector:
                    parts.append(f"Sector: {sector}")
                content = "\n".join(parts)[:4000]
                items.append(_make_deal(name, url, title, content, published_at))
                if len(items) >= ADB_MAX:
                    break
            num_found = (data.get("response") or {}).get("numFound") or 0
            start += ADB_PAGE
            if start >= num_found:
                break
    return items[:ADB_MAX]


async def scrape_adb(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """ADB — публичный SearchStax-индекс сайта ADB, фильтр Uzbekistan."""
    name = source["name"]
    items = await asyncio.to_thread(_adb_collect_sync, name)
    logger.info(f"  {name}: индекс вернул {len(items)} проектов (UZ)")
    return items


# --- EBRD projects Uzbekistan (публичный filterlistservlet JSON) ---

# GET к публичному filterlistservlet EBRD. countryFilters — URL-кодированная
# JSON-строка фильтра по стране. Content-Type ответа text/plain — парсим как
# JSON: {"resultCount":[{"resultCount":N}],"searchResult":[...]}.
EBRD_API_URL = "https://www.ebrd.com/bin/ebrd_dxp/filterlistservlet"
EBRD_PARENT = "/content/ebrd_dxp/uk/en/home/work-with-us/projects"
EBRD_PER_PAGE = 12
EBRD_MAX = 36   # потолок свежих проектов


def _ebrd_collect_sync(name: str) -> list[dict]:
    """Тянет UZ-проекты EBRD через filterlistservlet (newest-first), пагинация."""
    import json as _json
    items: list[dict] = []
    seen: set[str] = set()
    country_filter = _json.dumps({"country-filter": ["ebrd:countries/uzbekistan"]})
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": HTTP_UA},
                      follow_redirects=True) as client:
        page = 1
        while len(items) < EBRD_MAX and page <= 6:  # защитный потолок страниц
            params = {
                "parentPath": EBRD_PARENT,
                "cardType": "project",
                "currentPage": page,
                "sortBy": "newest-first",
                "countryFilters": country_filter,
            }
            resp = client.get(EBRD_API_URL, params=params)
            resp.raise_for_status()
            data = resp.json()  # Content-Type text/plain, но тело — JSON
            results = data.get("searchResult") or []
            if not results:
                break
            for r in results:
                title = (r.get("title") or "").strip()
                url = (r.get("projectUrl") or "").strip()
                if not title or not url:
                    continue
                if url in seen:
                    continue
                seen.add(url)
                published_at = parse_date_flexible(r.get("projectDate") or "")
                parts = [title]
                pid = (r.get("projectId") or "").strip()
                if pid:
                    parts.append(f"Project ID: {pid}")
                status = (r.get("projectStatus") or "").strip()
                if status:
                    parts.append(f"Status: {status}")
                sector = (r.get("projectSector") or "").strip()
                if sector:
                    parts.append(f"Sector: {sector}")
                desc = (r.get("description") or r.get("projectDescription") or "").strip()
                if desc:
                    parts.append(desc)
                content = "\n".join(parts)[:4000]
                items.append(_make_deal(name, url, title, content, published_at))
                if len(items) >= EBRD_MAX:
                    break
            page += 1
    return items[:EBRD_MAX]


async def scrape_ebrd(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """EBRD — публичный filterlistservlet JSON, фильтр Uzbekistan."""
    name = source["name"]
    items = await asyncio.to_thread(_ebrd_collect_sync, name)
    logger.info(f"  {name}: servlet вернул {len(items)} проектов (UZ)")
    return items


# --- World Bank projects Uzbekistan (официальный REST API, tier 1) ---

# Документированный публичный REST API: без auth/ключа/анти-бота, стабильный JSON.
WB_API_URL = "https://search.worldbank.org/api/v2/projects"
WB_FIELDS = (
    "id,project_name,boardapprovaldate,p2a_updated_date,url,status,"
    "totalcommamt,curr_total_commitment,lendinginstr,countrycode,countryshortname"
)


def _wb_amount(item: dict) -> tuple[float, str] | tuple[None, None]:
    """Возвращает (сумма_в_АБСОЛЮТНЫХ_USD, 'USD') либо (None, None).

    ⚠️ curr_total_commitment у World Bank выражен в МИЛЛИОНАХ USD — раньше его
    клали в текст как «N (USD millions)», и AI терял множитель (950 → $950
    вместо $950M). Теперь нормализуем здесь, детерминированно (×1e6).
    totalcommamt — уже абсолютная сумма (строка с запятыми)."""
    cur = item.get("curr_total_commitment")
    if cur not in (None, "", "0"):
        try:
            return float(str(cur).replace(",", "").strip()) * 1_000_000, "USD"
        except ValueError:
            pass
    amt = item.get("totalcommamt")
    if amt not in (None, "", "0"):
        try:
            return float(str(amt).replace(",", "").strip()), "USD"
        except ValueError:
            pass
    return None, None


def _wb_collect_sync(name: str) -> list[dict]:
    """Синхронно тянет проекты по Узбекистану через REST API World Bank.

    projects — это DICT, ключёванный по project_id (НЕ список) → .values().
    Пагинация через rows/os; rows=100 покрывает все ~93 проекта за один запрос.
    """
    items: list[dict] = []
    # order=desc уже сортирует по boardapprovaldate (документированный дефолт).
    params = {
        "format": "json",
        "countrycode": "UZ",
        "rows": 100,
        "os": 0,
        "fl": WB_FIELDS,
        "order": "desc",
    }
    data = None
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": HTTP_UA}) as client:
        # API изредка отдаёт транзиентный 5xx — ретраим до 3 раз.
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = client.get(WB_API_URL, params=params)
                if resp.status_code >= 500:
                    resp.raise_for_status()
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.HTTPStatusError, httpx.TransportError) as e:
                last_exc = e
                logger.warning(f"  World Bank API попытка {attempt + 1}/3: {e}")
        if data is None:
            raise last_exc or RuntimeError("World Bank API: no response")

    projects = data.get("projects") or {}
    if isinstance(projects, list):
        # На всякий случай: если API когда-нибудь вернёт список.
        iterable = projects
    else:
        iterable = list(projects.values())

    seen: set[str] = set()
    for proj in iterable:
        if not isinstance(proj, dict):
            continue
        # Belt-and-suspenders: убеждаемся, что это Узбекистан.
        cc = proj.get("countrycode")
        cc_ok = (cc == "UZ" or (isinstance(cc, list) and "UZ" in cc)
                 or (proj.get("countryshortname") or "").lower() == "uzbekistan")
        if not cc_ok:
            continue

        pid = (proj.get("id") or "").strip()
        title = (proj.get("project_name") or "").strip()
        url = (proj.get("url") or "").strip()
        if not url and pid:
            url = ("https://projects.worldbank.org/en/projects-operations/"
                   f"project-detail/{pid}")
        if not url or not title:
            continue
        if url in seen:
            continue
        seen.add(url)

        published_at = parse_date_flexible(proj.get("boardapprovaldate") or "")
        if not published_at:
            # p2a_updated_date: "YYYY-MM-DD HH:MM:SS.0" — нормализуем.
            upd = (proj.get("p2a_updated_date") or "").strip()
            if upd:
                published_at = parse_date_flexible(upd.split(".")[0].replace(" ", "T"))

        # Контент-первоисточник verbatim: только то, что в записи API.
        parts = [title]
        if pid:
            parts.append(f"Project ID: {pid}")
        status = (proj.get("status") or "").strip()
        if status:
            parts.append(f"Status: {status}")
        instr = (proj.get("lendinginstr") or "").strip()
        if instr:
            parts.append(f"Lending instrument: {instr}")
        amt_value, amt_currency = _wb_amount(proj)
        if amt_value is not None:
            # В тексте — однозначная абсолютная сумма (для evidence_snippet),
            # числовое поле — детерминированное (минует AI).
            parts.append(f"Total commitment: {amt_currency} {amt_value:,.0f}")
        if proj.get("boardapprovaldate"):
            parts.append(f"Board approval date: {proj['boardapprovaldate']}")
        content = "\n".join(parts)

        items.append(_make_deal(name, url, title, content, published_at,
                                amount_value=amt_value, amount_currency=amt_currency))

    return items[:MAX_ITEMS_PER_SOURCE]


async def scrape_worldbank(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """World Bank — официальный REST API (tier 1), фильтр countrycode=UZ."""
    name = source["name"]
    items = await asyncio.to_thread(_wb_collect_sync, name)
    logger.info(f"  {name}: API вернул {len(items)} проектов (UZ)")
    return items


# --- AIIB projects (статический data.js со всем списком проектов) ---

# Список проектов AIIB подгружается фронтом из статического JS-файла
# `var data=[ {...}, ... ];`. Тянем его напрямую и фильтруем economy=Uzbekistan.
AIIB_DATA_JS = "https://www.aiib.org/en/projects/list/.content/all-projects-data.js"
AIIB_BASE = "https://www.aiib.org"
AIIB_MAX = 30


def _aiib_collect_sync(name: str) -> list[dict]:
    """Тянет all-projects-data.js, парсит `var data=[...]`, фильтр Uzbekistan."""
    import json as _json
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": HTTP_UA},
                      follow_redirects=True) as client:
        resp = client.get(AIIB_DATA_JS)
        resp.raise_for_status()
        text = resp.text

    m = re.search(r"var\s+data\s*=\s*(\[.*\])\s*;?\s*$", text.strip(), re.S)
    if not m:
        raise RuntimeError("AIIB data.js: 'var data=[...]' не найден")
    arr = m.group(1)
    # Убираем висячие запятые перед ] и } (JS-литерал, не строгий JSON).
    arr = re.sub(r",\s*]", "]", arr)
    arr = re.sub(r",\s*}", "}", arr)
    data = _json.loads(arr)

    items: list[dict] = []
    seen: set[str] = set()
    for proj in data:
        if (proj.get("economy") or "").strip().lower() != "uzbekistan":
            continue
        title = (proj.get("name") or "").strip()
        path = (proj.get("path") or "").strip()
        if not title or not path:
            continue
        url = AIIB_BASE + path if path.startswith("/") else path
        if url in seen:
            continue
        seen.add(url)
        # date в data.js — год; берём как есть для published_at (ISO-нормализует
        # parse_date_flexible как YYYY → None, поэтому пишем год в контент).
        published_at = parse_date_flexible(proj.get("date") or "")
        parts = [title]
        for label, key in (("Year", "date"), ("Sector", "sector"),
                           ("Financing type", "financing_type"),
                           ("Status", "status"),
                           ("Approved funding", "approved_funding"),
                           ("Committed funding", "committed_funding")):
            val = (proj.get(key) or "").strip()
            if val:
                parts.append(f"{label}: {val}")
        content = "\n".join(parts)[:4000]
        items.append(_make_deal(name, url, title, content, published_at))
    return items[:AIIB_MAX]


async def scrape_aiib(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """AIIB — статический all-projects-data.js, фильтр economy=Uzbekistan."""
    name = source["name"]
    items = await asyncio.to_thread(_aiib_collect_sync, name)
    logger.info(f"  {name}: data.js вернул {len(items)} проектов (UZ)")
    return items


# --- IsDB projects ---

async def scrape_isdb(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    pattern = re.compile(r"/(projects|project)/", re.I)
    return await _generic_listing_scrape(crawler, source, pattern,
                                         must_match_keywords=["uzbekistan"])


# --- JICA news (server-rendered HTML пресс-релизов по фискальным годам) ---

JICA_BASE = "https://www.jica.go.jp"
JICA_FY = ("2026", "2025")
# Блок одного пресс-релиза: <a href="..."> ... <time>YYYY.MM.DD</time> ... title.
_JICA_ITEM_RE = re.compile(
    r'<a\s+href="(?P<href>[^"]+)"[^>]*>(?P<inner>.*?)</a>', re.S | re.I
)
_JICA_TIME_RE = re.compile(r"<time>([^<]+)</time>", re.I)


def _jica_collect_sync(name: str) -> list[dict]:
    """Тянет пресс-релизы JICA за FY 2026/2025, фильтр title по /uzbek/i."""
    items: list[dict] = []
    seen: set[str] = set()
    uz_re = re.compile(r"uzbek", re.I)
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": HTTP_UA},
                      follow_redirects=True) as client:
        for fy in JICA_FY:
            url = f"{JICA_BASE}/english/information/press/{fy}/index.html"
            try:
                resp = client.get(url)
                resp.raise_for_status()
            except Exception as e:
                logger.warning(f"  {name}: FY{fy} {e}")
                continue
            html = resp.text
            for m in _JICA_ITEM_RE.finditer(html):
                href = m.group("href").strip()
                inner = m.group("inner")
                tm = _JICA_TIME_RE.search(inner)
                if not tm:
                    continue  # карточки без <time> — нерелевантная навигация
                date_txt = tm.group(1).strip()
                # Заголовок: текст внутри <a> без даты и тегов.
                no_time = _JICA_TIME_RE.sub(" ", inner)
                title = strip_html(no_time)
                title = re.sub(re.escape(date_txt), " ", title).strip()
                title = re.sub(r"\s+", " ", title).strip()
                if not title or len(title) < 5:
                    continue
                if not uz_re.search(title):
                    continue
                full = href if href.startswith("http") else JICA_BASE + href
                if full in seen:
                    continue
                seen.add(full)
                # date "YYYY.MM.DD" → ISO.
                published_at = parse_date_flexible(date_txt.replace(".", "-"))
                content = f"{title}\nDate: {date_txt}"
                items.append(_make_deal(name, full, title, content, published_at))
    return items


async def scrape_jica(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """JICA — server-rendered пресс-релизы FY 2026/2025, фильтр title=uzbek."""
    name = source["name"]
    items = await asyncio.to_thread(_jica_collect_sync, name)
    logger.info(f"  {name}: HTML вернул {len(items)} UZ-релизов")
    return items


# --- US DFC press (RSS 2.0; фильтр press-releases + UZ/Central Asia) ---

DFC_RSS_URL = "https://www.dfc.gov/rss.xml"
DFC_PR_PREFIX = "https://www.dfc.gov/media/press-releases/"
_DFC_FILTER_RE = re.compile(r"\b(uzbek|tashkent|central asia)\b", re.I)


def _dfc_collect_sync(name: str) -> list[dict]:
    """Тянет RSS DFC, оставляет только press-releases про UZ/Central Asia."""
    items: list[dict] = []
    seen: set[str] = set()
    with httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": HTTP_UA},
                      follow_redirects=True) as client:
        resp = client.get(DFC_RSS_URL)
        resp.raise_for_status()
        xml = resp.text

    for m in re.finditer(r"<item>(.*?)</item>", xml, re.S | re.I):
        block = m.group(1)

        def _tag(t: str) -> str:
            mm = re.search(rf"<{t}>(.*?)</{t}>", block, re.S | re.I)
            return html_module.unescape(mm.group(1).strip()) if mm else ""

        url = _tag("link")
        if not url.startswith(DFC_PR_PREFIX):
            continue
        title = _tag("title")
        description = _tag("description")
        if not title:
            continue
        if not _DFC_FILTER_RE.search(f"{title}\n{description}"):
            continue
        if url in seen:
            continue
        seen.add(url)
        published_at = parse_date(_tag("pubDate"))
        content = (f"{title}\n{strip_html(description)}").strip()[:4000]
        items.append(_make_deal(name, url, title, content, published_at))
    return items


async def scrape_dfc(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """US DFC — RSS 2.0, press-releases, фильтр UZ/Tashkent/Central Asia."""
    name = source["name"]
    items = await asyncio.to_thread(_dfc_collect_sync, name)
    logger.info(f"  {name}: RSS вернул {len(items)} UZ-релизов")
    return items


# --- US EXIM news (server-rendered HTML, Drupal Views; UZ-фильтр на сервере) ---

# Нет официального JSON/REST API и нет RSS/Atom (все /feed,/rss → 404).
# Листинг — статический server-rendered HTML, обычный GET без анти-бота.
# UZ-фильтр выполняется СЕРВЕРОМ через exposed-filter параметр
# field_news_body_value=Uzbekistan (полнотекстовый поиск по телу новости).
EXIM_LISTING_URL = "https://www.exim.gov/news?field_news_body_value=Uzbekistan"
EXIM_BASE = "https://www.exim.gov"

# Regex-fallback по сырому HTML, если поменяются CSS-классы exposed-filter формы.
_EXIM_FALLBACK_RE = re.compile(
    r'views-field-field-release-date"><div class="field-content">(?P<date>.*?)</div>'
    r'.*?views-field-title"><span class="field-content"><a href="(?P<url>.*?)"'
    r'[^>]*>(?P<title>.*?)</a>',
    re.S,
)


def _exim_parse_rows(html: str, name: str) -> list[dict]:
    """Парсит листинг EXIM в deals. Сначала CSS (div.views-row), затем regex."""
    out: list[dict] = []
    seen: set[str] = set()
    soup = BeautifulSoup(html, "html.parser")

    for row in soup.select("div.views-row"):
        a = row.select_one("div.views-field-title span.field-content a")
        d = row.select_one("div.views-field-field-release-date .field-content")
        if not a or not a.get("href"):
            continue
        title = html_module.unescape(a.get_text(strip=True))
        if not title or len(title) < 5:
            continue
        url = urljoin(EXIM_BASE, a["href"])
        if url in seen:
            continue
        seen.add(url)
        date_txt = d.get_text(strip=True) if d else ""
        published_at = parse_date_flexible(date_txt)
        content = f"{title}\nRelease date: {date_txt}" if date_txt else title
        out.append(_make_deal(name, url, title, content, published_at))

    if out:
        return out

    # Fallback: классы exposed-filter формы переименованы — парсим сырой HTML.
    for m in _EXIM_FALLBACK_RE.finditer(html):
        title = html_module.unescape(m.group("title").strip())
        if not title or len(title) < 5:
            continue
        url = urljoin(EXIM_BASE, m.group("url").strip())
        if url in seen:
            continue
        seen.add(url)
        date_txt = m.group("date").strip()
        published_at = parse_date_flexible(date_txt)
        content = f"{title}\nRelease date: {date_txt}" if date_txt else title
        out.append(_make_deal(name, url, title, content, published_at))
    return out


def _exim_collect_sync(name: str) -> list[dict]:
    """Синхронно тянет UZ-новости EXIM. Пагинация Drupal Views: ?page=N (0-инд.).

    Если 0 строк распарсилось — guard: тянем общий /news и клиент-фильтруем
    по 'uzbekistan' в заголовке/href (на случай смены имени exposed-параметра)."""
    items: list[dict] = []
    seen: set[str] = set()
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True,
                      headers={"User-Agent": HTTP_UA}) as client:
        page = 0
        while page < 10:  # защитный потолок
            url = EXIM_LISTING_URL + (f"&page={page}" if page else "")
            resp = client.get(url)
            resp.raise_for_status()
            rows = _exim_parse_rows(resp.text, name)
            new_rows = [r for r in rows if r["url"] not in seen]
            for r in new_rows:
                seen.add(r["url"])
            items.extend(new_rows)
            # Есть ли следующая страница? (Drupal pager)
            soup = BeautifulSoup(resp.text, "html.parser")
            has_next = bool(soup.select_one("li.pager__item--next a, nav.pager a[rel=next]"))
            if not new_rows or not has_next:
                break
            page += 1

        # Guard: ничего не распарсилось → exposed-param мог смениться.
        if not items:
            logger.warning(f"  {name}: 0 строк по UZ-фильтру, fallback на /news")
            resp = client.get(f"{EXIM_BASE}/news")
            resp.raise_for_status()
            for r in _exim_parse_rows(resp.text, name):
                hay = f"{r['title']} {r['url']}".lower()
                if "uzbekistan" in hay and r["url"] not in seen:
                    seen.add(r["url"])
                    items.append(r)

    return items[:MAX_ITEMS_PER_SOURCE]


async def scrape_exim(crawler: AsyncWebCrawler, source: dict) -> list[dict]:
    """US EXIM — server-rendered HTML листинг, UZ-фильтр на сервере."""
    name = source["name"]
    items = await asyncio.to_thread(_exim_collect_sync, name)
    logger.info(f"  {name}: листинг вернул {len(items)} UZ-новостей")
    return items


# --- Реестр ---

# Ключи совпадают с config.yaml → institutional_sources[].name.
SCRAPERS = {
    "IFC project disclosures": scrape_ifc,
    "ADB projects Uzbekistan": scrape_adb,
    "EBRD projects Uzbekistan": scrape_ebrd,
    "World Bank projects Uzbekistan": scrape_worldbank,
    "AIIB projects": scrape_aiib,
    "IsDB projects": scrape_isdb,
    "JICA news": scrape_jica,
    "US DFC press": scrape_dfc,
    "US EXIM news": scrape_exim,
}


async def collect_institutional_async(sources: list[dict]) -> list[dict]:
    """Собирает deals со всех институциональных источников.

    Каждый источник в своём try/except + record_source_status → один упавший
    источник не валит прогон (healthcheck-style graceful degradation).
    """
    all_new: list[dict] = []
    async with AsyncWebCrawler(config=BROWSER_CONFIG) as crawler:
        for source in sources:
            name = source["name"]
            fn = SCRAPERS.get(name)
            if not fn:
                logger.warning(f"Нет институционального скрейпера для {name}")
                record_source_status(name, False, "no scraper registered")
                continue
            try:
                items = await fn(crawler, source)
                inserted = 0
                for d in items:
                    if insert_deal(d):
                        inserted += 1
                        all_new.append(d)
                        logger.info(f"  Новый deal [{name}]: {d['title'][:70]}")
                record_source_status(
                    name, True, f"{inserted} new / {len(items)} fetched"
                )
                logger.info(f"  {name}: {inserted} новых из {len(items)}")
            except Exception as e:
                logger.error(f"Ошибка скрейпинга {name}: {e}")
                record_source_status(name, False, str(e)[:300])
    return all_new


def collect_institutional(sources: list[dict]) -> list[dict]:
    """Синхронная обёртка."""
    return asyncio.run(collect_institutional_async(sources))
