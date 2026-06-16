"""Регуляторные сборщики (tier A, regulatory_events).

Два источника, оба переведены со скрейпинга HTML (блокировался Cloudflare /
Akamai) на устойчивые механизмы:

  • congress.gov — официальный Congress.gov API v3 (нужен CONGRESS_API_KEY в
    окружении; читается из os.environ, НИКОГДА не хардкодится). Трекаем
    Uzbekistan PNTR / Jackson-Vanik: общий поиск по биллям + поимённый трекинг
    конкретных биллей (HR 5917, S 3013, H.R.1024) по congress+type+number.
    Если ключа нет — источник помечается "no api key" и пропускается без падения.

  • OECD country risk classification — официальный «current» PDF на CDN
    content/dam (HTTP 200 к нормальному User-Agent, без anti-bot). Парсим
    pypdf, фильтруем строку Узбекистана (ISO alpha-3 == "UZB").

collect_regulatory() вставляет записи через insert_regulatory(), каждый
источник в своём try/except + record_source_status (graceful degradation).

ПРАВИЛА КОРРЕКТНОСТИ:
- Извлекаем ТОЛЬКО факты из источника. Статус билля = latestAction с
  congress.gov, с датой; никаких прогнозов о принятии. Категория риска OECD =
  колонка Current как есть. evidence/summary_ru заполняет стадия анализа.
"""
import asyncio
import os
import re
import logging
from datetime import datetime

import requests

from src.storage.database import insert_regulatory, record_source_status
from src.collectors.utils import strip_html, parse_date_flexible, make_external_id

logger = logging.getLogger(__name__)

MAX_ITEMS_PER_SOURCE = 25

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# ── Congress.gov API v3 ──────────────────────────────────────────
CONGRESS_API_BASE = "https://api.congress.gov/v3"
CONGRESS_WEB_BASE = "https://www.congress.gov"

# Поисковые фразы для общего поиска по биллям (релевантность фильтруем по
# заголовку/последнему действию: см. _is_relevant_bill).
CONGRESS_QUERIES = [
    "Uzbekistan normal trade relations",
    "Uzbekistan permanent normal trade relations",
    "Uzbekistan Jackson-Vanik",
]

# Ключевые слова, по которым отбираем релевантные билли из результатов поиска
# (Congress API /bill не ранжирует по query, поэтому фильтруем сами).
RELEVANCE_RE = re.compile(
    r"uzbek|jackson.?vanik|permanent normal trade|normal trade relation|pntr",
    re.I,
)

# Конкретные билли, которые трекаем поимённо (помимо общего поиска).
# Дефолт; переопределяется source["track_bills"] из config.yaml.
TRACKED_BILLS = ["HR 5917", "S 3013", "H.R.1024"]

# Конгрессы, в которых ищем поимённые билли (последние созывы).
TRACKED_CONGRESSES = [119, 118, 117, 116]

# Маппинг префиксов номеров биллей → bill type Congress API.
_BILL_TYPE_MAP = {
    "HR": "hr",
    "H.R.": "hr",
    "HRES": "hres",
    "H.RES.": "hres",
    "HJRES": "hjres",
    "HCONRES": "hconres",
    "S": "s",
    "S.": "s",
    "SRES": "sres",
    "SJRES": "sjres",
    "SCONRES": "sconres",
}


def _congress_get(path: str, api_key: str, params: dict | None = None) -> dict | None:
    """GET к Congress API. Возвращает JSON или None при ошибке/не-200."""
    p = {"api_key": api_key, "format": "json"}
    if params:
        p.update(params)
    url = f"{CONGRESS_API_BASE}/{path.lstrip('/')}"
    try:
        resp = requests.get(
            url, params=p, headers={"User-Agent": USER_AGENT}, timeout=30
        )
    except Exception as e:
        logger.warning(f"  Congress API {path}: {e}")
        return None
    if resp.status_code != 200:
        logger.warning(f"  Congress API {path}: HTTP {resp.status_code}")
        return None
    try:
        return resp.json()
    except ValueError:
        logger.warning(f"  Congress API {path}: невалидный JSON")
        return None


def _bill_web_url(bill: dict) -> str:
    """URL карточки билля на congress.gov (человекочитаемый)."""
    congress = bill.get("congress")
    btype = (bill.get("type") or "").lower()
    number = bill.get("number")
    # Тип в URL congress.gov: house-bill / senate-bill / house-resolution и т.п.
    web_type = {
        "hr": "house-bill",
        "s": "senate-bill",
        "hres": "house-resolution",
        "sres": "senate-resolution",
        "hjres": "house-joint-resolution",
        "sjres": "senate-joint-resolution",
        "hconres": "house-concurrent-resolution",
        "sconres": "senate-concurrent-resolution",
    }.get(btype, btype)
    if congress and web_type and number:
        return f"{CONGRESS_WEB_BASE}/bill/{congress}th-congress/{web_type}/{number}"
    # Фоллбэк — API-ссылка из самого билля.
    return bill.get("url") or CONGRESS_WEB_BASE


def _bill_to_event(name: str, bill: dict) -> dict:
    """Конвертирует объект bill из Congress API в regulatory_event dict."""
    title = bill.get("title") or ""
    congress = bill.get("congress")
    btype = (bill.get("type") or "").upper()
    number = bill.get("number")
    bill_label = f"{btype} {number} ({congress}th Congress)" if number else ""

    latest = bill.get("latestAction") or {}
    action_date = latest.get("actionDate")
    action_text = latest.get("text") or ""

    url = _bill_web_url(bill)

    # content = verbatim метка билля + последнее действие (факт со страницы).
    # event_type hint "jackson_vanik" — стадия анализа разберёт статус.
    parts = ["event_type: jackson_vanik"]
    if bill_label:
        parts.append(f"Bill: {bill_label}")
    if title:
        parts.append(f"Title: {title}")
    if action_date or action_text:
        parts.append(f"Latest Action: {action_date or ''} {action_text}".strip())
    content = "\n".join(parts)[:4000]

    published_at = parse_date_flexible(action_date) if action_date else None

    return {
        "source_type": "web",
        "source_name": name,
        "external_id": make_external_id(url),
        "title": title or bill_label or "Congress bill",
        "content": content,
        "url": url,
        "published_at": published_at,
        "language": "en",
    }


def _is_relevant_bill(bill: dict) -> bool:
    """Релевантен ли билль теме Uzbekistan PNTR / Jackson-Vanik.

    Congress API /bill не фильтрует по query, поэтому отбираем по заголовку и
    тексту последнего действия.
    """
    blob = " ".join(
        str(x or "")
        for x in (
            bill.get("title"),
            (bill.get("latestAction") or {}).get("text"),
        )
    )
    return bool(RELEVANCE_RE.search(blob))


def _parse_tracked_bill(label: str) -> tuple[str, str] | None:
    """'HR 5917' / 'S 3013' / 'H.R.1024' → (bill_type, number).

    Возвращает None, если формат не распознан.
    """
    s = label.strip().upper().replace(" ", "")
    m = re.match(r"^([A-Z.]+?)(\d+)$", s)
    if not m:
        return None
    prefix, number = m.group(1), m.group(2)
    btype = _BILL_TYPE_MAP.get(prefix) or _BILL_TYPE_MAP.get(prefix.rstrip("."))
    if not btype:
        return None
    return btype, number


def collect_congress(name: str, source: dict, api_key: str) -> list[dict]:
    """Собирает релевантные билли через Congress API v3.

    1) Общий поиск по биллям с post-фильтром на релевантность (Uzbekistan /
       Jackson-Vanik / normal trade relations).
    2) Поимённый трекинг конкретных биллей (HR 5917, S 3013, H.R.1024) по
       congress+type+number в последних созывах — добавляем те, чьи название
       или действие релевантны теме.
    """
    items: list[dict] = []
    seen_ids: set[str] = set()

    def _add(ev: dict):
        if ev["external_id"] in seen_ids:
            return
        seen_ids.add(ev["external_id"])
        items.append(ev)

    # 1) Общий поиск. Congress API /bill не ранжирует по query, поэтому берём
    #    последние обновлённые билли и фильтруем сами по релевантности.
    for query in CONGRESS_QUERIES:
        data = _congress_get(
            "bill",
            api_key,
            {"query": query, "limit": 250, "sort": "updateDate+desc"},
        )
        if not data:
            continue
        for bill in data.get("bills", []) or []:
            if _is_relevant_bill(bill):
                _add(_bill_to_event(name, bill))
        if len(items) >= MAX_ITEMS_PER_SOURCE:
            break

    # 2) Поимённые билли по номеру в последних созывах.
    tracked = source.get("track_bills") or TRACKED_BILLS
    for label in tracked:
        parsed = _parse_tracked_bill(label)
        if not parsed:
            logger.warning(f"  {name}: не распознал номер билля '{label}'")
            continue
        btype, number = parsed
        for congress in TRACKED_CONGRESSES:
            data = _congress_get(f"bill/{congress}/{btype}/{number}", api_key)
            if not data:
                continue
            bill = data.get("bill")
            if not bill:
                continue
            # Поимённые билли добавляем только если они действительно по теме —
            # номера переиспользуются между созывами (тот же HR 1024 в разных
            # созывах — совсем разные билли).
            if _is_relevant_bill(bill):
                _add(_bill_to_event(name, bill))

    logger.info(f"  {name}: релевантных биллей {len(items)}")
    return items[:MAX_ITEMS_PER_SOURCE]


# ── OECD country risk classification (current PDF) ───────────────
OECD_PDF_URL = (
    "https://www.oecd.org/content/dam/oecd/en/topics/policy-sub-issues/"
    "country-risk-classification/cre-crc-current-english.pdf"
)

_OECD_ROW_RE = re.compile(
    r"^\s*(\d+)\s+([A-Z]{3})\s+(.+?)\s+(\S+)\s+(\S+)(?:\s+(.*))?$"
)
_OECD_DATE_RE = re.compile(
    r"\b\d{1,2}\s+(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+\d{4}\b"
)


def collect_oecd(name: str, source: dict) -> list[dict]:
    """OECD country-risk: качаем «current» PDF и извлекаем строку Узбекистана.

    Эмитим событие об актуальной классификации Узбекистана; стадия анализа
    решает «change/no-change». title включает «valid as of» дату и категорию.
    """
    from pypdf import PdfReader  # локальный импорт — pypdf нужен только тут
    import io

    url = source.get("url") or OECD_PDF_URL
    try:
        resp = requests.get(
            url, headers={"User-Agent": USER_AGENT}, timeout=60
        )
    except Exception as e:
        logger.warning(f"  {name}: ошибка загрузки PDF: {e}")
        return []
    if resp.status_code != 200 or not resp.content:
        logger.warning(f"  {name}: HTTP {resp.status_code} при загрузке PDF")
        return []

    reader = PdfReader(io.BytesIO(resp.content))
    full = "\n".join((p.extract_text() or "") for p in reader.pages)

    # «Valid as of» дата из шапки; фоллбэк — /CreationDate из метаданных PDF.
    m = _OECD_DATE_RE.search(full)
    valid_as_of = m.group(0) if m else None
    published_at = parse_date_flexible(valid_as_of) if valid_as_of else None
    if not published_at:
        meta = reader.metadata or {}
        raw = meta.get("/CreationDate") or meta.get("/ModDate") or ""
        m2 = re.search(r"D:(\d{4})(\d{2})(\d{2})", str(raw))
        if m2:
            published_at = parse_date_flexible("-".join(m2.groups()))

    # Парсим строки стран; фильтруем Узбекистан по ISO alpha-3 "UZB".
    rows = []
    uz_row = None
    for line in full.splitlines():
        mm = _OECD_ROW_RE.match(line)
        if not mm:
            continue
        rows.append(mm.groups())
        if mm.group(2) == "UZB":
            uz_row = mm.groups()

    sample_count = len(rows)
    logger.info(
        f"  {name}: распарсено стран {sample_count}, "
        f"valid as of {valid_as_of or '?'}"
    )

    if not uz_row:
        logger.warning(f"  {name}: строка UZB не найдена в PDF")
        return []

    _, _, country, prev_cat, curr_cat, notes = uz_row
    valid_label = valid_as_of or "current"
    title = (
        f"OECD country risk classification updated (valid {valid_label}) — "
        f"Uzbekistan: category {curr_cat}"
    )
    content_parts = [
        "event_type: jackson_vanik",
        f"Source: OECD country risk classification (valid as of {valid_label})",
        f"Country: {country} (UZB)",
        f"Previous category: {prev_cat}",
        f"Current category: {curr_cat}",
        f"Parsed countries: {sample_count}",
    ]
    if notes:
        content_parts.append(f"Prevailing notes: {notes}")
    content = "\n".join(content_parts)[:4000]

    return [
        {
            "source_type": "web",
            "source_name": name,
            # external_id зависит от даты валидности и категории → новое событие
            # эмитится только при ИЗМЕНЕНИИ (новая дата или новая категория).
            "external_id": make_external_id(
                f"oecd-crc|{valid_label}|UZB|{curr_cat}"
            ),
            "title": title,
            "content": content,
            "url": url,
            "published_at": published_at,
            "language": "en",
        }
    ]


# ── Оркестрация ──────────────────────────────────────────────────
# Ключи совпадают с config.yaml → regulatory_sources[].name.
CONGRESS_SOURCE = "congress.gov Uzbekistan PNTR / Jackson-Vanik"
OECD_SOURCE = "OECD country risk classification"


def _collect_one(source: dict) -> tuple[list[dict], bool, str]:
    """Собирает один источник. Возвращает (events, ok, note)."""
    name = source["name"]

    if name == CONGRESS_SOURCE:
        api_key = os.environ.get("CONGRESS_API_KEY")
        if not api_key:
            logger.warning(f"  {name}: CONGRESS_API_KEY отсутствует — пропуск")
            return [], False, "no api key"
        events = collect_congress(name, source, api_key)
        return events, True, ""

    if name == OECD_SOURCE:
        events = collect_oecd(name, source)
        return events, True, ""

    logger.warning(f"Нет регуляторного сборщика для {name}")
    return [], False, "no collector registered"


def collect_regulatory(sources: list[dict]) -> list[dict]:
    """Собирает regulatory_events со всех регуляторных источников.

    Каждый источник — отдельный try/except + record_source_status.
    """
    all_new: list[dict] = []
    for source in sources:
        name = source["name"]
        try:
            items, ok, note = _collect_one(source)
            if not ok:
                # graceful skip (например, нет API-ключа) — не падаем.
                record_source_status(name, False, note)
                logger.info(f"  {name}: {note}")
                continue
            inserted = 0
            for ev in items:
                if insert_regulatory(ev):
                    inserted += 1
                    all_new.append(ev)
                    logger.info(f"  Новое событие [{name}]: {ev['title'][:70]}")
            record_source_status(
                name, True, f"{inserted} new / {len(items)} fetched"
            )
            logger.info(f"  {name}: {inserted} новых из {len(items)}")
        except Exception as e:
            logger.error(f"Ошибка сбора {name}: {e}")
            record_source_status(name, False, str(e)[:300])
    return all_new


# Обратная совместимость: async-обёртка (на случай внешних вызовов).
async def collect_regulatory_async(sources: list[dict]) -> list[dict]:
    return await asyncio.to_thread(collect_regulatory, sources)
