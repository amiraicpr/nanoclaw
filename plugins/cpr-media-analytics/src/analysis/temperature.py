"""Детерминированный расчёт «температуры» города и темы.

Заменяет произвольные оценки Claude X/10 в промптах на формулы,
основанные на агрегатах из БД. Каждый запуск даёт идентичный результат.

Две метрики:
    * city — общее настроение города на конкретную дату.
      10 = отлично, 1 = критически негативно. Чем выше, тем спокойнее.
    * topic — острота инфоповода в фокус-отчёте.
      10 = критично/максимально горячо, 1 = тихо.

Вход — словарь агрегатов; выход — словарь с числом, уровнем, эмодзи,
визуальным баром и breakdown для отображения.
"""
import math


# Темы повышенной серьёзности — острее реагирует общественность.
# safety НЕ включена: эта категория вбирает ДТП/мелкую преступность по всей
# стране и слишком часто срабатывает, искусственно занижая температуру.
# Здесь только реально кризисные для хокимията категории.
SEVERE_ISSUES = {"corruption", "demolition", "ecology"}


# Уровни города (10 = отлично, 1 = критично).
# Кортежи (нижний_порог, label, emoji)
_CITY_LEVELS = [
    (8.5, "отлично",       "🟢"),
    (7.0, "спокойно",      "🟢"),
    (5.5, "нейтрально",    "🟡"),
    (4.0, "напряжённо",    "🟠"),
    (2.5, "тяжело",        "🔴"),
    (0.0, "критично",      "⛔"),
]

# Уровни темы (10 = критично-горячо, 1 = тихо).
_TOPIC_LEVELS = [
    (9.0, "критично",      "⛔"),
    (7.5, "горячо",        "🔴"),
    (6.0, "напряжённо",    "🟠"),
    (4.0, "насторожённо",  "🟡"),
    (0.0, "спокойно",      "🟢"),
]


def _clamp(x: float, lo: float = 1.0, hi: float = 10.0) -> float:
    return max(lo, min(hi, x))


def _level(value: float, ladder: list[tuple[float, str, str]]) -> tuple[str, str]:
    for threshold, label, emoji in ladder:
        if value >= threshold:
            return label, emoji
    return ladder[-1][1], ladder[-1][2]


def _bar(value: float, width: int = 10) -> str:
    """10-блочный bar для значения 1..10."""
    filled = int(round((value - 1) / 9 * width))
    filled = max(0, min(width, filled))
    return "▓" * filled + "░" * (width - filled)


def _fmt_pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _fmt_signed(x: float) -> str:
    sign = "−" if x < 0 else "+"
    return f"{sign}{abs(x):.2f}"


def compute_city_temperature(stats: dict) -> dict:
    """Считает температуру города по агрегатам дня.

    stats ожидает ключи:
        total          — всего постов с анализом
        negative       — кол-во с is_negative=1
        avg_sent       — AVG(sentiment_score) в [-1..1] (или None)
        comments_total — всего комментариев с анализом (или 0)
        complaints     — кол-во с is_complaint=1 (или 0)
        severe_count   — кол-во постов с issue_type ∈ SEVERE_ISSUES (или 0)

    Формула (откалибрована на реальных данных проекта):
        T = 5.5 + 4*avg_sent − 2*neg_ratio − 1.5*complaint_ratio − 1.5*severity
        T = clamp(T, 1, 10)

    Базовый уровень 5.5 — «нейтрально с лёгким оптимизмом», т.к. в реальной
    выборке нормальный день имеет avg_sent ≈ +0.2.
    Вес avg_sent усилен до 4, чтобы дни сильнее отличались друг от друга.
    10 = отлично, 1 = критически негативно.
    """
    total = max(int(stats.get("total") or 0), 0)
    if total == 0:
        return _empty_city()

    negative = int(stats.get("negative") or 0)
    avg_sent = float(stats.get("avg_sent") or 0.0)
    comments_total = int(stats.get("comments_total") or 0)
    complaints = int(stats.get("complaints") or 0)
    severe_count = int(stats.get("severe_count") or 0)

    neg_ratio = negative / total
    complaint_ratio = complaints / max(comments_total, 1) if comments_total else 0.0
    severity = severe_count / total

    raw = 5.5 + 4.0 * avg_sent - 2.0 * neg_ratio - 1.5 * complaint_ratio - 1.5 * severity
    value = round(_clamp(raw), 1)
    label, emoji = _level(value, _CITY_LEVELS)

    return {
        "value": value,
        "level": label,
        "emoji": emoji,
        "bar": _bar(value),
        "breakdown": [
            ("Средний сентимент",        _fmt_signed(avg_sent)),
            ("Доля негатива",            f"{_fmt_pct(neg_ratio)} ({negative}/{total})"),
            ("Жалобы в комментариях",    f"{_fmt_pct(complaint_ratio)} ({complaints}/{comments_total})"),
            ("Острые темы",              f"{_fmt_pct(severity)} ({severe_count}/{total})"),
        ],
    }


def compute_topic_temperature(stats: dict) -> dict:
    """Считает температуру (остроту) темы для фокус-отчёта.

    stats ожидает ключи:
        total          — всего постов в фокусе
        positive       — кол-во positive
        negative       — кол-во negative
        comments_total — всего комментариев
        severe_count   — кол-во постов с issue_type ∈ SEVERE_ISSUES

    Формула (выше = ГОРЯЧЕЕ):
        T = 1 + 3*neg_share + 2*polarization + 2*volume_factor + 2*severe_share
        T = clamp(T, 1, 10)
    """
    total = max(int(stats.get("total") or 0), 0)
    if total == 0:
        return _empty_topic()

    positive = int(stats.get("positive") or 0)
    negative = int(stats.get("negative") or 0)
    comments_total = int(stats.get("comments_total") or 0)
    severe_count = int(stats.get("severe_count") or 0)

    neg_share = negative / total
    polarization = abs(positive - negative) / total
    severe_share = severe_count / total
    # Объём — log10 от (posts + comments + 1), нормированный на log10(50).
    # 50 публикаций+комментариев = volume_factor ≈ 1.0 (потолок).
    volume_raw = math.log10(total + comments_total + 1) / math.log10(50)
    volume_factor = min(1.0, volume_raw)

    raw = 1.0 + 3.0 * neg_share + 2.0 * polarization + 2.0 * volume_factor + 2.0 * severe_share
    value = round(_clamp(raw), 1)
    label, emoji = _level(value, _TOPIC_LEVELS)

    return {
        "value": value,
        "level": label,
        "emoji": emoji,
        "bar": _bar(value),
        "breakdown": [
            ("Доля негатива",      f"{_fmt_pct(neg_share)} ({negative}/{total})"),
            ("Поляризация",        _fmt_pct(polarization)),
            ("Объём обсуждения",   f"{total} публ. + {comments_total} комм."),
            ("Острые темы",        f"{_fmt_pct(severe_share)} ({severe_count}/{total})"),
        ],
    }


def format_temperature_block(t: dict, kind: str = "city") -> str:
    """Собирает HTML-блок температуры для Telegram.

    kind: "city" → «Температура города», "topic" → «Температура темы».
    Bar обёрнут в <code> для моноширинной отрисовки.
    """
    if not t or t.get("value") is None:
        return ""

    title = "Температура города" if kind == "city" else "Температура темы"
    lines = [
        f"🌡 <b>{title}: {t['value']}/10 — {t['level']}</b> {t['emoji']}",
        f"<code>{t['bar']}</code>",
    ]
    for label, val in t.get("breakdown", []):
        lines.append(f"   • {label}: {val}")
    return "\n".join(lines)


def _empty_city() -> dict:
    return {
        "value": None,
        "level": "нет данных",
        "emoji": "⚪",
        "bar": "░" * 10,
        "breakdown": [],
    }


def _empty_topic() -> dict:
    return _empty_city()
