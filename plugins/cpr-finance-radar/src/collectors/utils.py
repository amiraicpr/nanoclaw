"""Общие утилиты для сборщиков финансовых данных.

Адаптировано из cpr-media-analytics/src/collectors/utils.py: разбор дат,
очистка HTML и стабильное хеширование external_id для дедупликации.
"""
import re
import hashlib
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

# Узбекистан/Ташкент — UTC+5. Институциональные источники часто без таймзоны,
# нормализуем к этой.
TZ_TASHKENT = timezone(timedelta(hours=5))


def strip_html(text: str) -> str:
    """Убирает теги и схлопывает пробелы."""
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def parse_date(date_str: str) -> str | None:
    """RFC-2822 / RSS-дата → ISO-8601. None для пустой строки."""
    if not date_str:
        return None
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_TASHKENT)
        return dt.isoformat()
    except Exception:
        return datetime.now(TZ_TASHKENT).isoformat()


# ISO / институциональные форматы дат, встречающиеся на страницах (IFC, ADB,
# EBRD, World Bank, congress.gov, OECD). Пробуем по порядку, без домыслов.
_DATE_FORMATS = [
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d.%m.%Y",
    "%m/%d/%Y",
]


def parse_date_flexible(date_str: str) -> str | None:
    """Пытается распарсить дату в одном из институциональных форматов.

    Возвращает ISO-строку либо None (НЕ выдумывает дату — для финансовых
    записей лучше отсутствие даты, чем неверная).
    """
    if not date_str:
        return None
    s = date_str.strip()
    # Сначала пробуем ISO напрямую (с таймзоной или без).
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_TASHKENT)
        return dt.isoformat()
    except (ValueError, TypeError):
        pass
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=TZ_TASHKENT)
            return dt.isoformat()
        except ValueError:
            continue
    return None


def make_external_id(url_or_text: str) -> str:
    """Стабильный ключ дедупликации.

    Если на входе URL — возвращаем его как есть (уникален и читаем). Иначе —
    SHA-256-хеш текста (для записей без устойчивого URL, например пунктов
    листинга congress.gov). Тот же текст всегда даёт тот же id → insert_deal /
    insert_regulatory отбросят дубликат по UNIQUE(external_id).
    """
    if not url_or_text:
        return ""
    s = url_or_text.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return s
    return "sha256:" + hashlib.sha256(s.encode("utf-8")).hexdigest()
