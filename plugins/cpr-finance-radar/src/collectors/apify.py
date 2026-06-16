"""Тонкий клиент Apify — для источников, которые блокируют прямой запрос.

Используется ТОЧЕЧНО: большинство detail-страниц (AIIB, EBRD) тянутся обычным
httpx и парсятся детерминированно. Apify нужен там, где сайт отдаёт 403/JS-челлендж
прямому запросу (ADB) — актор `apify/website-content-crawler` рендерит страницу
в браузере (хорошие IP) и возвращает готовый `html`/`text`.

Токен: APIFY_API_TOKEN (из окружения; грузится run.py из .env, chmod 600).
СТАРАЙСЯ батчить — один прогон актора на список URL (а не на каждый), чтобы не
жечь compute units на STARTER-плане.
"""
import logging
import os

import httpx

logger = logging.getLogger(__name__)

APIFY_API = "https://api.apify.com/v2"
CONTENT_CRAWLER = "apify~website-content-crawler"
# Долгий таймаут: браузерный краулер на батче URL может идти минуты.
RUN_TIMEOUT = 600.0


def has_token() -> bool:
    return bool(os.environ.get("APIFY_API_TOKEN"))


def fetch_pages(urls: list[str], max_pages: int | None = None) -> dict[str, str]:
    """Тянет страницы через website-content-crawler (браузер), обходя анти-бот.

    Возвращает {url: text} — РЕНДЕРНЫЙ текст страницы (сохраняет табличную
    раскладку через табы, что и нужно парсеру финансирования ADB). Пустой dict,
    если токена нет или прогон не удался — вызывающий тогда просто оставляет
    суммы как есть (не валим пайплайн).
    """
    token = os.environ.get("APIFY_API_TOKEN")
    if not token or not urls:
        if not token:
            logger.warning("Apify: APIFY_API_TOKEN отсутствует — пропуск")
        return {}

    run_input = {
        "startUrls": [{"url": u} for u in urls],
        "maxCrawlPages": max_pages or len(urls),
        "maxCrawlDepth": 0,           # только сами стартовые URL, без обхода ссылок
        "crawlerType": "playwright:firefox",
        "proxyConfiguration": {"useApifyProxy": True},
    }
    try:
        # Токен — в заголовке (Bearer), НЕ query-параметром: иначе он светится в
        # URL httpx-логов (и в data/*.log launchd-джобов).
        resp = httpx.post(
            f"{APIFY_API}/acts/{CONTENT_CRAWLER}/run-sync-get-dataset-items",
            headers={"Authorization": f"Bearer {token}"},
            json=run_input,
            timeout=RUN_TIMEOUT,
        )
        resp.raise_for_status()
        items = resp.json()
    except Exception as e:  # noqa: BLE001 — сетевые/таймаут/HTTP: не валим сбор
        logger.warning(f"Apify fetch_pages: прогон не удался: {e}")
        return {}

    out: dict[str, str] = {}
    for it in items if isinstance(items, list) else []:
        u = (it.get("url") or (it.get("metadata") or {}).get("url") or "").strip()
        content = it.get("text") or it.get("html") or ""
        if u and content:
            out[u] = content
    logger.info(f"Apify: получено {len(out)}/{len(urls)} страниц")
    return out
