"""Обогащение сумм сделок с detail-страниц источников.

Многие листинг-API (ADB/EBRD/AIIB) не отдают сумму финансирования в листинге —
она только на странице проекта. Этот модуль тянет detail-страницу и извлекает
сумму ДЕТЕРМИНИРОВАННО (по разметке/таблице), а не через AI:

  • AIIB / EBRD — статичный HTML, прямой httpx + BeautifulSoup.
  • ADB        — отдаёт 403 на прямой запрос → через Apify-актор (browser).

Все суммы нормализуются к АБСОЛЮТНЫМ единицам (USD 385.1 million → 385_100_000).
"""
import logging
import re

import httpx
from bs4 import BeautifulSoup

from . import apify

logger = logging.getLogger(__name__)

HTTP_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HTTP_TIMEOUT = 30.0

# ── Парсер денег ─────────────────────────────────────────────────
_CUR = {"US$": "USD", "USD": "USD", "$": "USD", "EUR": "EUR", "€": "EUR", "UZS": "UZS"}
_MULT = {
    "billion": 1e9, "bn": 1e9, "млрд": 1e9,
    "million": 1e6, "mln": 1e6, "m": 1e6, "млн": 1e6,
    "thousand": 1e3, "k": 1e3,
}
# Валюта · число · (необязательный множитель словом, по границе слова).
_MONEY_RE = re.compile(
    r"(US\$|USD|EUR|UZS|€|\$)\s?([\d][\d.,]*)"
    r"(?:\s*(billion|bn|million|mln|млрд|млн|thousand|m|k)\b)?",
    re.I,
)


def parse_money(text: str) -> tuple[float, str] | tuple[None, None]:
    """'USD385.1 million' → (385100000.0,'USD'); 'USD 15,000,000.00' → (15000000.0,'USD').
    Запятые — разделители тысяч; точка — десятичная. Множитель (million/billion…)
    применяется ×. None если суммы нет."""
    if not text:
        return (None, None)
    m = _MONEY_RE.search(text)
    if not m:
        return (None, None)
    cur_raw, num_raw, mult_raw = m.group(1), m.group(2), (m.group(3) or "")
    cur = _CUR.get(cur_raw.upper(), "USD")
    try:
        val = float(num_raw.replace(",", ""))
    except ValueError:
        return (None, None)
    val *= _MULT.get(mult_raw.lower(), 1)
    return (val, cur)


# ── AIIB: пары .summary-item-name / .summary-item-value ──────────
# Поле суммы зовётся по-разному: «APPROVED FUNDING» (одобренные), «COMMITTED
# FUNDING», «PROPOSED FUNDING AMOUNT» (ещё не одобренные). Берём любое с
# «FUNDING»; одобренную/закоммиченную сумму предпочитаем предложенной.
def _amount_aiib(html: str) -> tuple[float, str] | tuple[None, None]:
    s = BeautifulSoup(html, "html.parser")
    funding = []  # (priority, value_text)
    for nm in s.select(".summary-item-name"):
        name = nm.get_text(strip=True).upper()
        if "FUNDING" not in name:
            continue
        val = nm.find_next(class_="summary-item-value")
        if not val:
            continue
        prio = 0 if ("APPROVED" in name or "COMMITTED" in name) else 1
        funding.append((prio, val.get_text(strip=True)))
    for _prio, text in sorted(funding, key=lambda x: x[0]):
        v = parse_money(text)
        if v[0]:
            return v
    return (None, None)


# ── EBRD: h2-метка → следующий <p> (EBRD finance важнее общей стоимости) ──
def _amount_ebrd(html: str) -> tuple[float, str] | tuple[None, None]:
    s = BeautifulSoup(html, "html.parser")
    for want in ("EBRD Finance Summary", "EBRD finance", "Total Project Cost"):
        for h in s.find_all(["h2", "h3"]):
            if want.lower() in h.get_text(strip=True).lower():
                p = h.find_next("p")
                if p:
                    v = parse_money(p.get_text(" ", strip=True))
                    if v[0]:
                        return v
    return (None, None)


# ── ADB: таблица финансирования (источник · сумма), несколько строк ──
# Суммируем собственные ресурсы ADB (Ordinary/Special capital resources, TA
# Special Fund …), исключая кофинансирование (Commercial Lenders / B-Loan /
# parallel), итоговые строки (Total) и встречное финансирование (Counterpart —
# деньги заёмщика, не внешние). Источник — поле прямо перед суммой; сумма бывает
# и «USD 250.00 million», и абсолютной «US$ 550,000.00» (TA-гранты).
_ADB_ROW = re.compile(
    r"([^\t\n]+)\t+((?:US\$|USD)\s?[\d.,]+(?:\s*million)?)", re.I
)
_ADB_SKIP = ("commercial", "cofinanc", "co-financ", "lender", "b-loan",
             "parallel", "total", "counterpart")


def _amount_adb(text: str) -> tuple[float, str] | tuple[None, None]:
    total, got = 0.0, False
    for src, money in _ADB_ROW.findall(text):
        if any(x in src.lower() for x in _ADB_SKIP):
            continue  # кофинансирование / итог / встречное — не финансирование ADB
        amt, _ = parse_money(money)
        if amt is not None:
            total += amt
            got = True
    return (total, "USD") if got else (None, None)


# ── Оркестрация ──────────────────────────────────────────────────
_DIRECT = {"AIIB": _amount_aiib, "EBRD": _amount_ebrd}  # статичный HTML, прямой httpx


def _fetch_direct(url: str) -> str | None:
    try:
        r = httpx.get(url, headers={"User-Agent": HTTP_UA},
                      timeout=HTTP_TIMEOUT, follow_redirects=True)
        if r.status_code == 200:
            return r.text
        logger.warning(f"  enrich: {url} → HTTP {r.status_code}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"  enrich: {url} → {type(e).__name__}: {e}")
    return None


def enrich_amounts(rows: list[dict], source: str) -> list[tuple[int, float, str]]:
    """Для списка сделок одного источника возвращает [(deal_id, amount, currency)].

    rows: [{"id":..., "url":...}]. source: 'AIIB'|'EBRD'|'ADB'. Сделки без url
    или без распознанной суммы пропускаются (тихо). ADB тянется батчем через
    Apify (один прогон актора), AIIB/EBRD — прямым httpx по странице.
    """
    rows = [r for r in rows if r.get("url", "").startswith("http")]
    if not rows:
        return []
    out: list[tuple[int, float, str]] = []

    if source == "ADB":
        pages = apify.fetch_pages([r["url"] for r in rows])
        for r in rows:
            text = pages.get(r["url"])
            if not text:
                continue
            amt, cur = _amount_adb(text)
            if amt:
                out.append((r["id"], amt, cur))
        return out

    parser = _DIRECT.get(source)
    if not parser:
        logger.warning(f"enrich: нет парсера для источника {source}")
        return []
    for r in rows:
        html = _fetch_direct(r["url"])
        if not html:
            continue
        amt, cur = parser(html)
        if amt:
            out.append((r["id"], amt, cur))
    return out
