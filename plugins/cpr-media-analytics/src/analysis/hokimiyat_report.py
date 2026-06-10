"""Генерация ежедневного аналитического отчёта по хокимияту Ташкента."""
import json
import logging
from collections import Counter
from datetime import datetime
from anthropic import Anthropic

from src.analysis.temperature import (
    SEVERE_ISSUES,
    compute_city_temperature,
    format_temperature_block,
)
from src.display import display_title, lang_tag
from src.analysis.source_trust import tag
from src.storage.database import get_connection
from src.collectors.utils import TZ_TASHKENT

logger = logging.getLogger(__name__)

REPORT_PROMPT = """Ты — аналитик медиамониторинга хокимията города Ташкент.
Подготовь ежедневный аналитический отчёт на русском на основе данных.

ВАЖНО: НЕ включай в отчёт ни заголовок, ни строку с датой, ни блок «Температура города» —
их собирает Python автоматически. Начинай отчёт сразу с раздела «📰 Главные темы дня».

⚠️ ПРАВИЛА ТОЧНОСТИ (КРИТИЧНО — нарушение недопустимо):
1. Данные ниже — ТОЛЬКО собранные публикации СМИ, соцсетей и гражданских каналов + комментарии. Здесь НЕТ официальных каналов хокимията и его пресс-службы. Поэтому ты НЕ можешь знать, отреагировал хокимият или нет.
2. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО писать или намекать «власти не отреагировали», «не ответили», «молчат», «бездействие», «реакции нет», «проигнорировали». Отсутствие поста об ответе ≠ отсутствие ответа.
3. Отделяй проверенные факты от непроверенных. Посты из гражданских/блогерских/соцсетевых каналов и комментарии — это НЕПРОВЕРЕННЫЕ утверждения. Подавай их как «по сообщениям жителей», «в соцсетях пишут», «утверждается», а не как установленный факт.
4. Каждый пункт «Требует внимания» опирается на конкретные публикации из данных ниже. Не раздувай единичный непроверенный сигнал до критического — помечай такие как «непроверенный сигнал из соцсетей, требует проверки».
5. Не придумывай факты, цифры и события, которых нет в данных.
6. У каждой публикации стоит метка доверия источника: 🟢 офиц. источник (СМИ/госорган, проверяемо), 🟡 блогер/эксперт (мнение), 🔴 непроверенный (жалобный/гражданский канал/FB — слух). Серьёзные сигналы (ЧП, отключения, обвинения, бездействие) выноси в «Требует внимания» ТОЛЬКО если их подтверждает источник 🟢 ЛИБО ≥2 независимых источника. Одиночный 🔴 — это «непроверенный сигнал, требует проверки», НЕ повод для тревоги. На эти метки опирайся, разделяя факты и непроверенное.

ДАННЫЕ:

Статистика:
- Всего публикаций: {total_posts}
- О хокимияте: {hokimiyat_posts}
- Негативных: {negative_posts} ({neg_percent}%)
- Позитивных: {positive_posts}
- Источников: {sources_count}
- Комментариев: {comments_count}
- Жалоб в комментариях: {complaints_count}

Распределение по типам проблем:
{issue_stats}

Упомянутые районы:
{district_stats}

Упомянутые чиновники:
{officials_list}

Топ авторов-комментаторов:
{top_commenters}

ПУБЛИКАЦИИ О ХОКИМИЯТЕ (негативные первые):
{hokimiyat_details}

ЖАЛОБЫ ИЗ КОММЕНТАРИЕВ:
{complaints}

ЗАДАНИЕ: Подготовь отчёт строго в этом HTML-формате (для Telegram).
Начинай ПРЯМО с раздела «Главные темы дня», без приветствия и без заголовка:

📰 <b>Главные темы дня:</b>
[3-5 тем, каждая — одна строка с emoji]

⚠️ <b>Проблемы и негатив:</b>
[Перечисли ключевые негативные публикации с указанием типа проблемы и района, если есть]

👔 <b>Упомянутые лица:</b>
[Чиновники с контекстом: за что хвалят/критикуют]

🏘 <b>Районы:</b>
[Какие районы чаще упоминаются и в каком контексте]

💬 <b>Голос горожан:</b>
[Главные темы из комментариев, жалобы, предложения — 2-3 пункта]

🔔 <b>Требует внимания хокимията:</b>
[Раздели на две группы: «✅ Подтверждено» (🟢 или ≥2 источника) и «🔎 К проверке — не эскалировать без подтверждения» (одиночный 🔴/непроверенное). Конкретные пункты. Непроверенный сигнал НЕ подавай как срочную проблему; добавь к нему шаг проверки.]

📈 <b>Статистика:</b>
Публикаций: {total_posts} | О хокимияте: {hokimiyat_posts}
Негатив: {negative_posts} ({neg_percent}%) | Комментариев: {comments_count} | Жалоб: {complaints_count}
Источников: {sources_count}

Пиши кратко, конкретно. Только HTML-теги (b, i, a). Без markdown."""


def gather_daily_data() -> dict:
    """Собирает все данные для ежедневного отчёта."""
    conn = get_connection()
    today = datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d")

    # Все posts-запросы фильтруют по published_at (с fallback на collected_at).
    # Это критично: collected_at = «когда мы скачали», а нам нужно «когда вышло».
    # Иначе мартовская публикация, подобранная скрейпером сегодня с главной,
    # попадает в дайджест за апрель.
    DAY_FILTER = "substr(COALESCE(published_at, collected_at), 1, 10) = ?"

    # Общая статистика
    severe_placeholders = ",".join("?" * len(SEVERE_ISSUES))
    severe_params = tuple(SEVERE_ISSUES)
    stats = conn.execute(
        f"""SELECT
             COUNT(*) as total,
             SUM(CASE WHEN hokimiyat_related THEN 1 ELSE 0 END) as hokimiyat,
             SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) as negative,
             SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END) as positive,
             COUNT(DISTINCT source_name) as sources,
             AVG(sentiment_score) as avg_sent,
             SUM(CASE WHEN issue_type IN ({severe_placeholders}) THEN 1 ELSE 0 END) as severe_count
           FROM posts WHERE {DAY_FILTER} AND analyzed_at IS NOT NULL""",
        severe_params + (today,),
    ).fetchone()
    stats = dict(stats) if stats else {}

    # Посты о хокимияте
    hok_posts = conn.execute(
        f"""SELECT title, title_ru, language, source_type, source_name,
                  sentiment_label, sentiment_score,
                  summary, officials, district, issue_type, url, city
           FROM posts
           WHERE hokimiyat_related = 1 AND {DAY_FILTER}
           ORDER BY sentiment_score ASC""",
        (today,),
    ).fetchall()

    # Все негативные (не только хокимият)
    neg_posts = conn.execute(
        f"""SELECT title, title_ru, language, source_type, source_name,
                  sentiment_score, issue_type, district, url
           FROM posts
           WHERE is_negative = 1 AND {DAY_FILTER}
           ORDER BY sentiment_score ASC LIMIT 15""",
        (today,),
    ).fetchall()

    # Типы проблем
    issues = conn.execute(
        f"""SELECT issue_type, COUNT(*) as cnt
           FROM posts
           WHERE issue_type IS NOT NULL AND {DAY_FILTER}
           GROUP BY issue_type ORDER BY cnt DESC""",
        (today,),
    ).fetchall()

    # Районы
    districts = conn.execute(
        f"""SELECT district, COUNT(*) as cnt,
                  SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) as neg
           FROM posts
           WHERE district IS NOT NULL AND {DAY_FILTER}
           GROUP BY district ORDER BY cnt DESC""",
        (today,),
    ).fetchall()

    # Чиновники
    all_officials = []
    off_rows = conn.execute(
        f"SELECT officials FROM posts WHERE officials IS NOT NULL AND {DAY_FILTER}",
        (today,),
    ).fetchall()
    for row in off_rows:
        try:
            offs = json.loads(row[0])
            for o in offs:
                name = o.get("name", "")
                if name and name != "?" and len(name) > 2:
                    all_officials.append(f"{name} ({o.get('context', 'mentioned')})")
        except (json.JSONDecodeError, TypeError):
            pass

    # Комментарии
    comments_stats = conn.execute(
        """SELECT COUNT(*) as total,
                  SUM(CASE WHEN is_complaint THEN 1 ELSE 0 END) as complaints
           FROM comments WHERE collected_at LIKE ?""",
        (f"{today}%",),
    ).fetchone()
    comments_stats = dict(comments_stats) if comments_stats else {"total": 0, "complaints": 0}

    # Жалобы
    complaints = conn.execute(
        """SELECT c.author, c.content, c.issue_type, c.district, p.title as post_title
           FROM comments c JOIN posts p ON c.post_id = p.id
           WHERE c.is_complaint = 1 AND c.collected_at LIKE ?
           ORDER BY c.id DESC LIMIT 10""",
        (f"{today}%",),
    ).fetchall()

    # Топ комментаторов за сегодня
    top_comm = conn.execute(
        """SELECT author, COUNT(*) as cnt,
                  SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) as neg
           FROM comments
           WHERE author IS NOT NULL AND collected_at LIKE ?
           GROUP BY author ORDER BY cnt DESC LIMIT 5""",
        (f"{today}%",),
    ).fetchall()

    conn.close()

    return {
        "date": today,
        "stats": stats,
        "hokimiyat_posts": [dict(r) for r in hok_posts],
        "negative_posts": [dict(r) for r in neg_posts],
        "issues": [dict(r) for r in issues],
        "districts": [dict(r) for r in districts],
        "officials": all_officials,
        "comments_stats": comments_stats,
        "complaints": [dict(r) for r in complaints],
        "top_commenters": [dict(r) for r in top_comm],
    }


def _format_hokimiyat_details(posts: list[dict]) -> str:
    if not posts:
        return "Нет публикаций о хокимияте за сегодня."
    lines = []
    for p in posts:
        score = p.get("sentiment_score") or 0
        label = p.get("sentiment_label", "?")
        officials = ""
        if p.get("officials"):
            try:
                offs = json.loads(p["officials"])
                officials = ", ".join(o.get("name", "") for o in offs if o.get("name") and o["name"] != "?")
            except (json.JSONDecodeError, TypeError):
                pass

        tier = tag(p.get('source_name', ''), p.get('source_type', ''))
        parts = [f"{tier} [{label}:{score:+.1f}] {p.get('source_name','')}: {p.get('title','')[:80]}"]
        if p.get("summary"):
            parts.append(f"  → {p['summary']}")
        details = []
        if officials:
            details.append(f"Лица: {officials}")
        if p.get("district"):
            details.append(f"Район: {p['district']}")
        if p.get("issue_type"):
            details.append(f"Тип: {p['issue_type']}")
        if details:
            parts.append(f"  {' | '.join(details)}")
        if p.get("url"):
            parts.append(f"  URL: {p['url']}")
        lines.append("\n".join(parts))
    return "\n\n".join(lines)


def _format_complaints(complaints: list[dict]) -> str:
    if not complaints:
        return "Нет жалоб в комментариях."
    return "\n".join(
        f"- {c.get('author', 'Аноним')}: \"{c.get('content', '')[:120]}\""
        for c in complaints
    )


def generate_daily_report(model: str = "claude-3-haiku-20240307") -> str | None:
    """Генерирует полный ежедневный отчёт. Возвращает HTML для Telegram."""
    data = gather_daily_data()
    stats = data["stats"]
    total = stats.get("total", 0)

    if not total:
        logger.info("Нет данных за сегодня для отчёта")
        return None

    neg = stats.get("negative", 0)
    neg_percent = round(neg / total * 100) if total else 0

    issue_stats = "\n".join(
        f"  {r['issue_type']}: {r['cnt']}" for r in data["issues"]
    ) or "Нет данных"

    district_stats = "\n".join(
        f"  {r['district']}: {r['cnt']} (негатив: {r['neg']})" for r in data["districts"]
    ) or "Нет данных"

    officials_counter = Counter(data["officials"])
    officials_list = "\n".join(
        f"  {name}: {cnt} упоминаний" for name, cnt in officials_counter.most_common(10)
    ) or "Нет данных"

    top_commenters = "\n".join(
        f"  {r['author']}: {r['cnt']} комментариев (негатив: {r['neg']})"
        for r in data["top_commenters"]
    ) or "Нет данных"

    prompt = REPORT_PROMPT.format(
        total_posts=total,
        hokimiyat_posts=stats.get("hokimiyat", 0),
        negative_posts=neg,
        neg_percent=neg_percent,
        positive_posts=stats.get("positive", 0),
        sources_count=stats.get("sources", 0),
        comments_count=data["comments_stats"].get("total", 0),
        complaints_count=data["comments_stats"].get("complaints", 0),
        issue_stats=issue_stats,
        district_stats=district_stats,
        officials_list=officials_list,
        top_commenters=top_commenters,
        hokimiyat_details=_format_hokimiyat_details(data["hokimiyat_posts"]),
        complaints=_format_complaints(data["complaints"]),
        date=data["date"],
    )

    try:
        client = Anthropic()
        response = client.messages.create(
            model=model,
            max_tokens=1500,
            temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        report_body = response.content[0].text.strip()
    except Exception as e:
        logger.error(f"Ошибка генерации отчёта: {e}")
        return None

    # Детерминированный блок температуры — считаем в Python и инжектим в начало.
    temp = compute_city_temperature({
        "total": total,
        "negative": neg,
        "avg_sent": stats.get("avg_sent"),
        "comments_total": data["comments_stats"].get("total", 0),
        "complaints": data["comments_stats"].get("complaints", 0),
        "severe_count": stats.get("severe_count", 0),
    })
    temp_block = format_temperature_block(temp, kind="city")

    header = (
        f"📊 <b>Ежедневный отчёт: медиамониторинг Ташкента</b>\n"
        f"📅 {data['date']}\n\n"
        f"{temp_block}\n\n"
    )
    logger.info(f"Ежедневный отчёт сгенерирован, температура={temp.get('value')}")
    return header + report_body


def generate_post_list_message(date: str | None = None) -> str:
    """Генерирует список публикаций о хокимияте со ссылками (без AI)."""
    conn = get_connection()
    if date is None:
        date = datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d")

    posts = conn.execute(
        """SELECT title, title_ru, language, source_type, source_name,
                  sentiment_label, sentiment_score, url, issue_type, district
           FROM posts
           WHERE hokimiyat_related = 1
             AND substr(COALESCE(published_at, collected_at), 1, 10) = ?
           ORDER BY sentiment_score ASC""",
        (date,),
    ).fetchall()
    conn.close()

    if not posts:
        return ""

    emoji_map = {"negative": "🔴", "neutral": "⚪", "positive": "🟢"}
    lines = [f"📋 <b>Публикации о хокимияте — {date}</b>\n"]

    for p in posts:
        p = dict(p)
        em = emoji_map.get(p.get("sentiment_label", ""), "⚪")
        score = p.get("sentiment_score") or 0
        title = display_title(p, max_len=70)
        lang = lang_tag(p)
        url = p.get("url", "")
        source = p.get("source_name", "")
        issue = p.get("issue_type", "")
        district = p.get("district", "")

        meta = []
        if issue:
            meta.append(issue)
        if district:
            meta.append(district)
        meta_str = f" ({', '.join(meta)})" if meta else ""

        if url:
            lines.append(f'{em} {lang}<a href="{url}">{title}</a>')
        else:
            lines.append(f"{em} {lang}{title}")
        lines.append(f"   {source}{meta_str} [{score:+.1f}]\n")

    return "\n".join(lines)
