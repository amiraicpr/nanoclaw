"""Фокус-отчёты по теме/персоне/району/проблеме.
Два режима: short (быстрый, только БД) и detailed (с research через поисковики).
"""
import json
import logging
from datetime import datetime
from collections import Counter
from anthropic import Anthropic

from src.analysis.temperature import (
    SEVERE_ISSUES,
    compute_topic_temperature,
    format_temperature_block,
)
from src.analysis.temperature import (
    SEVERE_ISSUES,
    compute_topic_temperature,
    format_temperature_block,
)
from src.display import display_title, lang_tag
from src.analysis.source_trust import tag
from src.storage.database import get_connection
from src.collectors.utils import TZ_TASHKENT

logger = logging.getLogger(__name__)


# === SHORT REPORT PROMPT ===

SHORT_FOCUS_PROMPT = """Ты — аналитик медиамониторинга. Подготовь краткий фокус-отчёт.

ФОКУС: {focus}
ТИП: {focus_type}

ДАННЫЕ ({total_posts} публикаций, {total_comments} комментариев):

Публикации:
{posts_details}

Комментарии:
{comments_details}

ВАЖНО: НЕ включай заголовок «Фокус-анализ» и блок температуры — их добавит Python.
Начинай отчёт сразу с раздела «📊 Краткая сводка».

⚠️ ПРАВИЛА ТОЧНОСТИ (КРИТИЧНО): данные — только собранные публикации и комментарии; официальных каналов хокимията здесь НЕТ. НЕ делай выводов, отреагировали власти или нет; ЗАПРЕЩЕНО писать «власти молчат / не отреагировали / бездействие» — отсутствие данных ≠ бездействие. Отделяй факты от непроверенного: гражданские/блогерские/соцсетевые посты и комментарии — непроверенные утверждения, подавай как «по сообщениям жителей», «утверждается». Не придумывай факты, цифры, имена и события, которых нет в данных. У каждой публикации стоит метка доверия источника: 🟢 офиц. (проверяемо) / 🟡 блогер (мнение) / 🔴 непроверенный (жалобный/гражданский/FB — слух). Серьёзные сигналы и «бездействие» учитывай только при 🟢 или ≥2 независимых источниках; одиночный 🔴 — «непроверенный сигнал, проверить».

📊 <b>Краткая сводка:</b>
[2-3 предложения: суть и общее настроение]

📰 <b>Найдено публикаций:</b> {total_posts}
💬 <b>Комментариев:</b> {total_comments}
⚠️ <b>Негативных:</b> {negative_count}
✅ <b>Позитивных:</b> {positive_count}

🎯 <b>Ключевые события:</b>
[3-5 главных публикаций со ссылками]

🗣 <b>Что говорят люди:</b>
[Основные мнения из комментариев]

👥 <b>Связанные лица:</b>
[Упомянутые персоны]

📈 <b>Динамика:</b>
[Куда движется обсуждение]

💡 <b>Выводы:</b>
[2-3 вывода для хокимията]

Пиши кратко. Только HTML (b, i, a). Без markdown."""


# === DETAILED REPORT PROMPT ===

DETAILED_FOCUS_PROMPT = """Ты — старший аналитик медиамониторинга хокимията Ташкента.
Подготовь ДЕТАЛЬНЫЙ исследовательский отчёт по инфоповоду.

ВАЖНО: НЕ включай в отчёт ни заголовок, ни блок «Температура темы» —
их собирает Python автоматически. Начинай отчёт сразу с раздела «📊 Краткая сводка».

ФОКУС: {focus}
ТИП: {focus_type}
ПЕРИОД: {date_range}

МАСШТАБ:
- Публикаций: {total_posts} (новых через research: {new_count})
- Комментариев: {total_comments}
- Источников: {sources_list}
- Сентимент: позитив {positive_count} / негатив {negative_count} / нейтрал {neutral_count}

ВСЕ ПУБЛИКАЦИИ (по датам):
{posts_details}

ВСЕ КОММЕНТАРИИ:
{comments_details}

УПОМЯНУТЫЕ ЛИЦА:
{officials_list}

РАЙОНЫ:
{districts_list}

КЛЮЧЕВЫЕ СЛОВА ИЗ RESEARCH:
{keywords}

ЗАДАНИЕ: Подготовь ДЕТАЛЬНЫЙ отчёт строго в HTML-формате для Telegram.
Используй все данные максимально полно. Не экономь на деталях.

ВАЖНО: НЕ включай в отчёт ни заголовок «Фокус-анализ», ни блок «Температура темы» —
их собирает Python автоматически. Начинай отчёт сразу с раздела «📊 Краткая сводка».

⚠️ ПРАВИЛА ТОЧНОСТИ (КРИТИЧНО): данные — только собранные публикации и комментарии; официальных каналов хокимията здесь НЕТ. НЕ делай выводов, отреагировали власти или нет; ЗАПРЕЩЕНО писать «власти молчат / не отреагировали / бездействие» — отсутствие данных ≠ бездействие. Отделяй факты от непроверенного: гражданские/блогерские/соцсетевые посты и комментарии — непроверенные утверждения, подавай как «по сообщениям жителей», «утверждается». Не придумывай факты, цифры, имена и события, которых нет в данных. У каждой публикации стоит метка доверия источника: 🟢 офиц. (проверяемо) / 🟡 блогер (мнение) / 🔴 непроверенный (жалобный/гражданский/FB — слух). Серьёзные сигналы и «бездействие» учитывай только при 🟢 или ≥2 независимых источниках; одиночный 🔴 — «непроверенный сигнал, проверить».

📊 <b>Краткая сводка:</b>
[3-5 предложений: суть инфоповода, главный посыл, общая тональность, почему это важно]

📈 <b>Масштаб и охват:</b>
• Публикаций: {total_posts} (новых: {new_count})
• Комментариев: {total_comments}
• Источников: {sources_count}
• Сентимент: 🟢{positive_count} ⚪{neutral_count} 🔴{negative_count}

⏱ <b>Хронология событий:</b>
[Timeline: ключевые публикации по датам в порядке появления. Формат: дата — что произошло]

🎯 <b>Ключевые факты:</b>
[Только факты, прямо присутствующие в собранных публикациях: даты, цифры, решения, имена, места. НЕ выдумывай и не выводи из отсутствия данных. Непроверенные утверждения помечай «по сообщениям...». Маркированный список]

⚔️ <b>Позиции сторон:</b>
<b>📢 Официальная позиция:</b>
[Что говорят власти/чиновники — ТОЛЬКО если это есть в собранных данных. Если официальных заявлений в источниках нет — напиши «в собранных источниках официальная позиция не представлена». НЕ интерпретируй отсутствие как молчание или бездействие.]

<b>👥 Общественное мнение:</b>
[Что говорят горожане в комментариях]

<b>⚡ Точки расхождения:</b>
[Где конфликт интересов]

💬 <b>Голос горожан (ключевые цитаты):</b>
[3-5 самых показательных цитат из комментариев с именами авторов. Формат:
"цитата" — Автор]

👥 <b>Действующие лица:</b>
[Все упомянутые чиновники с должностями и контекстом упоминания]

🏘 <b>География:</b>
[Районы, улицы, объекты из материалов]

📈 <b>Динамика сентимента:</b>
[Как менялось настроение — нарастает/затихает, обосновать]

🔗 <b>Связанные темы:</b>
[Что ещё всплывает в обсуждениях этого инфоповода]

⚠️ <b>Риски для хокимията:</b>
[Конкретные риски — что может обостриться, на что обратить внимание]

💡 <b>Рекомендации по коммуникации:</b>
[3-5 конкретных шагов: что сказать, что сделать, как реагировать]

Требования:
- Используй HTML-теги: b, i, a. Ссылки — <a href="...">текст</a>
- Никакого markdown
- Все разделы обязательны
- Будь конкретен: называй имена, даты, цитаты
- Не дублируй одну и ту же мысль
"""


def gather_focus_data(focus: str, focus_type: str = "topic") -> dict:
    """Собирает данные по фокусу из базы."""
    conn = get_connection()
    focus_lower = focus.lower()

    # Строим WHERE в зависимости от типа
    if focus_type == "district":
        where = "district = ?"
        params: tuple = (focus,)
    elif focus_type == "issue":
        where = "issue_type = ?"
        params = (focus,)
    elif focus_type == "person":
        where = (
            "(LOWER(officials) LIKE ? OR LOWER(title) LIKE ? "
            "OR LOWER(IFNULL(title_ru,'')) LIKE ? OR LOWER(content) LIKE ?)"
        )
        params = (
            f"%{focus_lower}%", f"%{focus_lower}%",
            f"%{focus_lower}%", f"%{focus_lower}%",
        )
    else:  # topic
        # Разбиваем запрос на слова и ищем по каждому (OR)
        words = [w.lower() for w in focus.split() if len(w) > 3]
        if len(words) <= 1:
            where = (
                "(LOWER(title) LIKE ? OR LOWER(IFNULL(title_ru,'')) LIKE ? "
                "OR LOWER(content) LIKE ? OR LOWER(summary) LIKE ?)"
            )
            params = (
                f"%{focus_lower}%", f"%{focus_lower}%",
                f"%{focus_lower}%", f"%{focus_lower}%",
            )
        else:
            # Ищем хоть одно слово
            conditions = []
            params_list = []
            for w in words:
                conditions.append(
                    "(LOWER(title) LIKE ? OR LOWER(IFNULL(title_ru,'')) LIKE ? "
                    "OR LOWER(content) LIKE ? OR LOWER(summary) LIKE ?)"
                )
                params_list.extend([f"%{w}%", f"%{w}%", f"%{w}%", f"%{w}%"])
            where = " OR ".join(conditions)
            params = tuple(params_list)

    posts = conn.execute(
        f"""SELECT id, title, title_ru, language, source_name, sentiment_label, sentiment_score,
                  summary, officials, district, issue_type, url, published_at, content, source_type
           FROM posts
           WHERE ({where}) AND (duplicate_of IS NULL)
           ORDER BY published_at DESC LIMIT 50""",
        params,
    ).fetchall()
    posts = [dict(p) for p in posts]

    comments: list[dict] = []
    if posts:
        post_ids = [p["id"] for p in posts]
        placeholders = ",".join("?" * len(post_ids))
        rows = conn.execute(
            f"""SELECT author, content, sentiment_label, summary, issue_type, district, is_complaint
               FROM comments
               WHERE post_id IN ({placeholders})
               ORDER BY id DESC LIMIT 50""",
            post_ids,
        ).fetchall()
        comments = [dict(r) for r in rows]

        # Доп. комментарии по тексту
        if focus_type in ("person", "topic"):
            extra_rows = conn.execute(
                """SELECT author, content, sentiment_label, summary, issue_type, district, is_complaint
                   FROM comments
                   WHERE LOWER(content) LIKE ?
                   ORDER BY id DESC LIMIT 20""",
                (f"%{focus_lower}%",),
            ).fetchall()
            existing_keys = {(c["author"], (c.get("content") or "")[:50]) for c in comments}
            for row in extra_rows:
                c = dict(row)
                key = (c["author"], (c.get("content") or "")[:50])
                if key not in existing_keys:
                    comments.append(c)

    conn.close()
    return {
        "focus": focus,
        "focus_type": focus_type,
        "posts": posts,
        "comments": comments,
    }


def _format_posts(posts: list[dict], max_posts: int = 25) -> str:
    if not posts:
        return "Публикаций не найдено."
    lines = []
    for p in posts[:max_posts]:
        score = p.get("sentiment_score") or 0
        label = p.get("sentiment_label", "?")
        date = (p.get("published_at") or "")[:10]
        src_type = p.get("source_type", "")
        marker = " [NEW]" if src_type == "research" else ""
        tier = tag(p.get('source_name', ''), src_type)
        line = f"[{date}] {tier} [{label}:{score:+.1f}]{marker} {p.get('source_name','')}: {p.get('title','')[:100]}"
        if p.get("summary"):
            line += f"\n  → {p['summary']}"
        if p.get("url"):
            line += f"\n  URL: {p['url']}"
        lines.append(line)
    return "\n\n".join(lines)


def _format_comments(comments: list[dict], max_comments: int = 30) -> str:
    if not comments:
        return "Комментариев не найдено."
    lines = []
    for c in comments[:max_comments]:
        label = c.get("sentiment_label", "?")
        marker = "[ЖАЛОБА] " if c.get("is_complaint") else ""
        text = (c.get("content") or "")[:200]
        lines.append(f"[{label}] {marker}{c.get('author', 'Аноним')}: {text}")
    return "\n".join(lines)


def _collect_officials(posts: list[dict]) -> list[str]:
    """Собирает список всех упомянутых чиновников."""
    officials = []
    for p in posts:
        if p.get("officials"):
            try:
                offs = json.loads(p["officials"])
                for o in offs:
                    name = o.get("name", "")
                    ctx = o.get("context", "")
                    if name and name != "?" and len(name) > 2:
                        officials.append(f"{name} ({ctx})")
            except (json.JSONDecodeError, TypeError):
                pass
    counter = Counter(officials)
    return [f"{name}: {cnt}" for name, cnt in counter.most_common(15)]


def _collect_districts(posts: list[dict], comments: list[dict]) -> list[str]:
    """Собирает упомянутые районы."""
    districts = []
    for p in posts:
        if p.get("district"):
            districts.append(p["district"])
    for c in comments:
        if c.get("district"):
            districts.append(c["district"])
    counter = Counter(districts)
    return [f"{d}: {cnt}" for d, cnt in counter.most_common(10)]


def generate_short_focus_report(focus: str, focus_type: str = "topic", model: str = "claude-3-haiku-20240307") -> str | None:
    """Короткий фокус-отчёт только по базе."""
    data = gather_focus_data(focus, focus_type)
    posts = data["posts"]
    comments = data["comments"]

    if not posts and not comments:
        return f"📭 По запросу <b>{focus}</b> ничего не найдено в базе."

    neg = sum(1 for p in posts if p.get("sentiment_label") == "negative")
    pos = sum(1 for p in posts if p.get("sentiment_label") == "positive")
    dates = sorted([p.get("published_at", "")[:10] for p in posts if p.get("published_at")])
    date_range = f"{dates[0]} — {dates[-1]}" if dates else "—"

    prompt = SHORT_FOCUS_PROMPT.format(
        focus=focus,
        focus_type=focus_type,
        date_range=date_range,
        total_posts=len(posts),
        total_comments=len(comments),
        negative_count=neg,
        positive_count=pos,
        posts_details=_format_posts(posts, max_posts=15),
        comments_details=_format_comments(comments, max_comments=15),
    )

    try:
        client = Anthropic()
        response = client.messages.create(
            model=model,
            max_tokens=2000,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        report_body = response.content[0].text.strip()
    except Exception as e:
        logger.error(f"Ошибка генерации short отчёта: {e}")
        return None

    severe_count = sum(1 for p in posts if p.get("issue_type") in SEVERE_ISSUES)
    neu = sum(1 for p in posts if p.get("sentiment_label") == "neutral")
    temp = compute_topic_temperature({
        "total": len(posts),
        "positive": pos,
        "negative": neg,
        "comments_total": len(comments),
        "severe_count": severe_count,
    })
    temp_block = format_temperature_block(temp, kind="topic")
    header = (
        f"🔍 <b>Фокус-анализ: {focus}</b>\n"
        f"📅 {date_range}\n\n"
        f"{temp_block}\n\n"
    )
    return header + report_body


def generate_detailed_focus_report(
    focus: str,
    focus_type: str = "topic",
    model: str = "claude-3-haiku-20240307",
    new_count: int = 0,
    keywords: list[str] | None = None,
) -> str | None:
    """Детальный фокус-отчёт (после research)."""
    data = gather_focus_data(focus, focus_type)
    posts = data["posts"]
    comments = data["comments"]

    if not posts and not comments:
        return f"📭 По запросу <b>{focus}</b> ничего не найдено."

    neg = sum(1 for p in posts if p.get("sentiment_label") == "negative")
    pos = sum(1 for p in posts if p.get("sentiment_label") == "positive")
    neu = sum(1 for p in posts if p.get("sentiment_label") == "neutral")

    sources = sorted(set(p.get("source_name", "") for p in posts if p.get("source_name")))
    sources_list = ", ".join(sources)
    sources_count = len(sources)

    dates = sorted([p.get("published_at", "")[:10] for p in posts if p.get("published_at")])
    date_range = f"{dates[0]} — {dates[-1]}" if dates else "—"

    officials_list = "\n".join(_collect_officials(posts)) or "Нет данных"
    districts_list = "\n".join(_collect_districts(posts, comments)) or "Нет данных"
    kw_str = ", ".join(keywords or []) or "—"

    prompt = DETAILED_FOCUS_PROMPT.format(
        focus=focus,
        focus_type=focus_type,
        date_range=date_range,
        total_posts=len(posts),
        new_count=new_count,
        total_comments=len(comments),
        sources_list=sources_list,
        sources_count=sources_count,
        positive_count=pos,
        negative_count=neg,
        neutral_count=neu,
        posts_details=_format_posts(posts, max_posts=40),
        comments_details=_format_comments(comments, max_comments=40),
        officials_list=officials_list,
        districts_list=districts_list,
        keywords=kw_str,
    )

    try:
        client = Anthropic()
        response = client.messages.create(
            model=model,
            max_tokens=4000,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        report_body = response.content[0].text.strip()
    except Exception as e:
        logger.error(f"Ошибка генерации detailed отчёта: {e}")
        return None

    # Детерминированная температура темы — Python считает, не Claude.
    severe_count = sum(1 for p in posts if p.get("issue_type") in SEVERE_ISSUES)
    temp = compute_topic_temperature({
        "total": len(posts),
        "positive": pos,
        "negative": neg,
        "comments_total": len(comments),
        "severe_count": severe_count,
    })
    temp_block = format_temperature_block(temp, kind="topic")

    header = (
        f"🔍 <b>Фокус-анализ (детальный): {focus}</b>\n"
        f"📅 {date_range}\n\n"
        f"{temp_block}\n\n"
    )
    logger.info(f"Detailed focus отчёт: температура={temp.get('value')}")
    return header + report_body


def generate_sources_block(focus: str, focus_type: str = "topic") -> str:
    """Генерирует блок с полным списком источников."""
    data = gather_focus_data(focus, focus_type)
    posts = data["posts"]
    if not posts:
        return ""

    lines = [f"📰 <b>Источники по теме «{focus}» ({len(posts)} публикаций):</b>\n"]
    emoji = {"negative": "🔴", "neutral": "⚪", "positive": "🟢"}

    for p in posts[:30]:
        em = emoji.get(p.get("sentiment_label", ""), "⚪")
        date = (p.get("published_at") or "")[:10]
        title = display_title(p, max_len=90)
        lang = lang_tag(p)
        url = p.get("url") or ""
        src = p.get("source_name", "")
        src_type = p.get("source_type", "")
        marker = " 🆕" if src_type == "research" else ""

        if url:
            lines.append(f'{em} [{date}] {lang}<a href="{url}">{title}</a>')
        else:
            lines.append(f"{em} [{date}] {lang}{title}")
        lines.append(f"   {src}{marker}\n")

    return "\n".join(lines)
