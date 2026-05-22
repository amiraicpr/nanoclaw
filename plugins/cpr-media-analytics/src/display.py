"""Утилиты для отображения постов в HTML-отчётах Telegram."""


def display_title(post: dict, max_len: int | None = None) -> str:
    """Возвращает русский заголовок (title_ru), с fallback на оригинал."""
    title = post.get("title_ru") or post.get("title") or ""
    if max_len:
        return title[:max_len]
    return title


def lang_tag(post: dict) -> str:
    """Ярлык языка оригинала: '[uz] ', '[ru] ', '[tg] ' или ''.

    Показывается рядом с переведённым заголовком, чтобы оператор видел
    происхождение публикации.
    """
    lang = (post.get("language") or "").lower().strip()
    if lang in ("ru", "uz", "en"):
        return f"[{lang}] "
    if post.get("source_type") == "telegram":
        return "[tg] "
    return ""
