"""Краулер ВОЗМОЖНОСТЕЙ финансирования с продуктовых страниц банков-проводников.

Двухуровневый обход: листинг кредитных продуктов банка → ссылки на конкретные
продукты → текст каждой страницы. Текст уходит в AI-извлечение (analyze_program
в categorize.py), результат пишется в таблицу `programs`.

Инструмент по источнику (как в стратегии): статичные сайты — httpx+BS4; сайты с
анти-ботом/JS (Davr 403, Agrobank JS) — через Apify-актор (apify.fetch_pages).
Паттерн «функция/конфиг на банк + graceful degradation» — как в institutional.py.
"""
import logging
import re
import warnings
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

# Часть листингов берём из sitemap (XML); парсим тем же html.parser ради <loc> —
# глушим предупреждение «XML как HTML», поведение нас устраивает.
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from . import apify

logger = logging.getLogger(__name__)

HTTP_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HTTP_TIMEOUT = 30.0

# Конфиг банков-проводников. mode: 'direct' (httpx) | 'apify' (анти-бот/JS).
# link_substr — отбор продуктовых ссылок на листинге; lang_skip — мусорные пути.
BANK_SOURCES = [
    {
        "bank": "Hamkorbank", "mode": "direct",
        "listing": "https://hamkorbank.uz/business/credits-for-business/",
        "base": "https://hamkorbank.uz",
        "link_substr": "/business/credits-for-business/",
    },
    {
        "bank": "Ipak Yuli Bank", "mode": "direct",
        "listing": "https://ipakyulibank.uz/business/credits",
        "base": "https://ipakyulibank.uz",
        "link_substr": "/credit",
    },
    {
        "bank": "SQB", "mode": "direct",
        # Бизнес-хаб: продукты-сиблинги /en/business/<slug> (кредитные линии,
        # SME green loan, исламское торговое финансирование, банк-гарантии…).
        "listing": "https://sqb.uz/en/business/",
        "base": "https://sqb.uz",
        "link_substr": "/business/",
    },
    # Анти-бот / JS — через Apify:
    {
        "bank": "Davr Bank", "mode": "apify",
        "listing": "https://davrbank.uz/uz/business/loans",
        "base": "https://davrbank.uz",
        "link_substr": "/loan",
    },
    {
        "bank": "Agrobank", "mode": "apify",
        # JS-SPA: статичный шелл без ссылок, поэтому граф продуктов берём из
        # Bitrix-sitemap (link_source, httpx, бесплатно), а контент страниц —
        # через Apify. Продукты: /uz/business/loans/<slug> (СМБ-кредиты).
        "listing": "https://agrobank.uz/uz/business/loans",
        "link_source": "https://agrobank.uz/sitemap-iblock-14.xml",
        "base": "https://agrobank.uz",
        "link_substr": "/business/loans/",
    },
    # ── ИНОСТРАННЫЕ банки, работающие В УЗБЕКИСТАНЕ (кредитуют предприятия УЗ
    #    напрямую). URL подтверждены разведкой 2026-06-16. ────────────────
    {
        "bank": "KDB Bank Uzbekistan", "mode": "direct",   # Korea Development Bank
        "listing": "https://kdb.uz/business",
        "base": "https://kdb.uz", "link_substr": "/credit",
    },
    {
        "bank": "Tenge Bank", "mode": "direct",            # Halyk (Казахстан)
        "listing": "https://tengebank.uz/business",
        "base": "https://tengebank.uz", "link_substr": "/smelending/",
    },
    {
        "bank": "Saderat Bank", "mode": "direct",          # Иран
        "listing": "https://saderatbank.uz",
        "base": "https://saderatbank.uz", "link_substr": "kredit",
    },
    {
        "bank": "TBC UZ", "mode": "direct",                # Грузия (цифровой)
        "listing": "https://tbcbank.uz/business",
        "base": "https://tbcbank.uz", "link_substr": "/business/product/credit",
    },
    {
        "bank": "Ziraat Bank Uzbekistan", "mode": "apify", # Турция (JS-рендер)
        # Контент кредит-страниц рендерится JS (Apify), но граф ссылок есть в
        # статичной разметке. Сайт плоский (продукты-сиблинги, не дети) — листинг
        # бизнес-кредитов даёт ссылку на корпоративные условия кредитования.
        "listing": "https://ziraatbank.uz/uz/kreditlar787",
        "base": "https://ziraatbank.uz", "link_substr": "kredit",
    },
]

# Сегменты, которые НЕ продукты (розница физлиц). Языковые префиксы сюда НЕ
# входят — листинги Agrobank/Ziraat/SQB сами живут под /uz//en/, их нельзя
# отбрасывать; вместо этого язык-дубли схлопываются по нормализованному пути.
_SKIP_PATH = ("/physical/",)
_LANG_SEG = {"uz", "en", "ru", "tr", "kk", "qq"}
_NOISE_TAGS = ("script", "style", "noscript", "nav", "header", "footer", "svg", "form")


def _lang_norm(path: str) -> str:
    """Ключ дедупа язык-версий: вырезает ведущий языковой сегмент пути.
    /en/business/x и /uz/business/x → /business/x (одна страница)."""
    parts = path.strip("/").split("/")
    if parts and parts[0].lower() in _LANG_SEG:
        parts = parts[1:]
    return "/" + "/".join(parts)


def _clean_text(html: str) -> str:
    s = BeautifulSoup(html, "html.parser")
    for t in s(_NOISE_TAGS):
        t.decompose()
    text = re.sub(r"\n{3,}", "\n\n", s.get_text("\n", strip=True))
    return text


def _title(html: str) -> str:
    s = BeautifulSoup(html, "html.parser")
    h = s.find(["h1"]) or s.find("title")
    return h.get_text(strip=True) if h else ""


def _product_links(listing_html: str, src: dict) -> list[str]:
    """Ссылки на конкретные продукты с листинга: содержат link_substr, глубже
    самого листинга, без розницы /physical/ и анкеров. Язык-версии одной страницы
    схлопываются по нормализованному пути (оставляем первую). Источник ссылок —
    теги <a href> ИЛИ <loc> (sitemap, для банков без статичного листинга)."""
    s = BeautifulSoup(listing_html, "html.parser")
    base = src["base"]
    substr = src["link_substr"].lower()
    listing_norm = _lang_norm(urlparse(src["listing"]).path.rstrip("/"))
    hrefs = [a["href"] for a in s.find_all("a", href=True)]
    hrefs += [loc.get_text(strip=True) for loc in s.find_all("loc")]  # sitemap
    out, seen = [], set()
    for raw in hrefs:
        href = raw.split("#")[0].split("?")[0]
        if not href or substr not in href.lower():
            continue
        url = urljoin(base, href)
        path = urlparse(url).path.rstrip("/")
        norm = _lang_norm(path)
        # глубже листинга (конкретный продукт), не сам листинг, не розница
        if len(norm) <= len(listing_norm):
            continue
        if any(sk in url.lower() for sk in _SKIP_PATH):
            continue
        if norm in seen:  # язык-дубль уже взят
            continue
        seen.add(norm)
        out.append(url)
    return out


def _fetch_direct(url: str) -> str | None:
    try:
        r = httpx.get(url, headers={"User-Agent": HTTP_UA},
                      timeout=HTTP_TIMEOUT, follow_redirects=True)
        if r.status_code == 200:
            return r.text
        logger.warning(f"  programs: {url} → HTTP {r.status_code}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"  programs: {url} → {type(e).__name__}: {e}")
    return None


def crawl_bank(src: dict, limit: int = 12) -> list[dict]:
    """Возвращает кандидатов [{source_name, url, title, content}] для одного банка.
    Сам листинг + до limit продуктовых страниц. Не падает на сбое отдельной страницы."""
    bank = src["bank"]
    # 1) листинг → перечень продуктовых ссылок. Сами ССЫЛКИ всегда берём прямым
    # httpx (бесплатно): даже у JS-сайтов (Agrobank/Ziraat) граф ссылок есть в
    # статичной разметке или в sitemap (link_source). Apify-актор отдаёт лишь
    # очищенный контент без <a>, поэтому для извлечения ссылок не годится.
    listing_html = _fetch_direct(src.get("link_source", src["listing"]))
    if not listing_html:
        logger.warning(f"{bank}: листинг недоступен ({src.get('link_source', src['listing'])})")
        return []

    links = _product_links(listing_html, src)[:limit]
    logger.info(f"{bank}: продуктовых ссылок — {len(links)}")
    if not links:
        return []

    # 2) страницы продуктов
    cands: list[dict] = []
    if src["mode"] == "apify":
        pages = apify.fetch_pages(links)
        for url in links:
            html = pages.get(url)
            if html:
                cands.append({"source_name": bank, "url": url,
                              "title": _title(html), "content": _clean_text(html)[:6000]})
    else:
        for url in links:
            html = _fetch_direct(url)
            if html:
                cands.append({"source_name": bank, "url": url,
                              "title": _title(html), "content": _clean_text(html)[:6000]})
    return cands


def crawl_programs(bank: str | None = None, limit: int = 12) -> list[dict]:
    """Кандидаты по всем банкам (или одному, если задан bank)."""
    sources = [s for s in BANK_SOURCES if not bank or s["bank"].lower() == bank.lower()]
    cands: list[dict] = []
    for src in sources:
        try:
            cands.extend(crawl_bank(src, limit=limit))
        except Exception as e:  # noqa: BLE001 — один банк не должен валить остальные
            logger.warning(f"{src['bank']}: краул не удался: {e}")
    return cands
