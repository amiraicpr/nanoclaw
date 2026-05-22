"""Общие утилиты для сборщиков данных."""
import re
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

TZ_TASHKENT = timezone(timedelta(hours=5))


def strip_html(text: str) -> str:
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def parse_date(date_str: str) -> str | None:
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_TASHKENT)
        return dt.isoformat()
    except Exception:
        return datetime.now(TZ_TASHKENT).isoformat()
