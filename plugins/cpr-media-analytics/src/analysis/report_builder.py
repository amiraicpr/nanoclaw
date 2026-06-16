"""Построитель данных для нового двухязычного отчётного слоя.

Собирает из БД полную структуру данных одного отчёта (за дату + половину
дня) в виде language-neutral словаря с русским текстом. Этот словарь —
единственный вход и для HTML-рендера (src/delivery/html_report.py), и для
переводчика на узбекский-латиницу (src/analysis/report_translator.py).

Разделы (которых нет в старых отчётах, есть у конкурента):
  • executive summary (резюме для руководства);
  • кластеризация в ключевые проблемы с доказательной базой (N постов);
  • по каждой проблеме — РЕКОМЕНДАЦИЯ (ведомство · срок · KPI, помечена как
    черновик-проект) и МИРОВЫЕ ПРИМЕРЫ из курируемой базы (с источником!);
  • анализ комментариев (похвала / критика / нейтрально);
  • таблица платформа × сентимент;
  • выборка самих постов.

Дисциплина достоверности:
  • рекомендации — это AI-ЧЕРНОВИК, помечается «проект, требует утверждения»,
    а не факт;
  • мировые примеры берутся ТОЛЬКО из world_examples.py (проверены вручную,
    с офиц. ссылками) — AI их не выдумывает;
  • при ошибке AI всё деградирует в детерминированные заглушки, отчёт всё
    равно собирается.
"""
import json
import logging
from collections import Counter
from datetime import datetime

from src.analysis.temperature import (
    SEVERE_ISSUES,
    compute_city_temperature,
)
from src.analysis.source_trust import tier_of, tier_label
from src.analysis.world_examples import examples_for
from src.analysis.claude_cli_client import ClaudeCliClient
from src.storage.database import get_connection
from src.collectors.utils import TZ_TASHKENT

logger = logging.getLogger(__name__)

DAY_FILTER = "substr(COALESCE(published_at, collected_at), 1, 10) = ?"

# Тематический скоуп: отчёт для Хокимията ТАШКЕНТА — только материалы о городе
# или о хокимияте/хокиме. Иначе в отчёт просачиваются другие регионы (Самарканд
# и т.п.). Применяется ко ВСЕМ выборкам постов.
TASHKENT_SCOPE = "(is_tashkent_city = 1 OR hokimiyat_related = 1)"

# Человекочитаемые названия типов проблем (RU). Переводятся на UZ как обычный
# текст (ключ "label" входит в TRANSLATABLE).
ISSUE_LABELS = {
    "safety": "Безопасность и ЧП",
    "utilities": "Коммунальные услуги (ЖКХ)",
    "corruption": "Коррупция и прозрачность",
    "ecology": "Экология и озеленение",
    "infrastructure": "Инфраструктура",
    "urban": "Городская среда и застройка",
    "business": "Бизнес и предпринимательство",
    "healthcare": "Здравоохранение",
    "budget": "Бюджет и финансы",
    "social": "Социальная сфера",
    "transport": "Транспорт",
    "education": "Образование",
    "construction": "Строительство",
    "land": "Земельные вопросы",
    "demolition": "Снос построек",
    "other": "Прочее",
}

# Профильное ведомство-адресат (черновое предложение для рекомендации).
ISSUE_DEPARTMENTS = {
    "utilities": "Управление ЖКХ хокимията г. Ташкента",
    "transport": "Главное управление транспорта г. Ташкента",
    "ecology": "Управление экологии и озеленения",
    "infrastructure": "Управление капитального строительства",
    "construction": "Управление архитектуры и градостроительства",
    "urban": "Управление архитектуры и градостроительства",
    "corruption": "Аппарат хокима · служба внутреннего контроля",
    "safety": "ГУВД г. Ташкента · профильные службы",
    "healthcare": "Управление здравоохранения",
    "education": "Управление народного образования",
    "budget": "Финансовое управление хокимията",
    "social": "Управление по труду и соцзащите",
    "land": "Управление земельных ресурсов и кадастра",
    "demolition": "Управление архитектуры и градостроительства",
    "business": "Управление развития предпринимательства",
    "other": "Профильное управление хокимията",
}

PERIOD_LABELS = {"am": "Утренний выпуск (08:00)", "pm": "Вечерний выпуск (17:30)"}


def _issue_label(issue: str | None) -> str:
    return ISSUE_LABELS.get(issue or "", (issue or "прочее").capitalize())


# ───────────────────────── сбор сырых данных ─────────────────────────

def _gather_raw(conn, date: str) -> dict:
    severe_ph = ",".join("?" * len(SEVERE_ISSUES))
    stats = conn.execute(
        f"""SELECT COUNT(*) total,
               SUM(CASE WHEN hokimiyat_related THEN 1 ELSE 0 END) hokimiyat,
               SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) negative,
               SUM(CASE WHEN sentiment_label='positive' THEN 1 ELSE 0 END) positive,
               SUM(CASE WHEN sentiment_label='neutral' THEN 1 ELSE 0 END) neutral,
               COUNT(DISTINCT source_name) sources,
               AVG(sentiment_score) avg_sent,
               SUM(CASE WHEN issue_type IN ({severe_ph}) THEN 1 ELSE 0 END) severe_count
           FROM posts WHERE {DAY_FILTER} AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}""",
        tuple(SEVERE_ISSUES) + (date,),
    ).fetchone()
    stats = dict(stats) if stats else {}

    # платформа × сентимент
    platform_rows = conn.execute(
        f"""SELECT source_type,
               SUM(CASE WHEN sentiment_label='positive' THEN 1 ELSE 0 END) pos,
               SUM(CASE WHEN sentiment_label='neutral'  THEN 1 ELSE 0 END) neu,
               SUM(CASE WHEN sentiment_label='negative' THEN 1 ELSE 0 END) neg,
               COUNT(*) total
           FROM posts WHERE {DAY_FILTER} AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}
           GROUP BY source_type ORDER BY total DESC""",
        (date,),
    ).fetchall()

    # динамика — 7 дней до и включая дату
    dynamics = conn.execute(
        f"""SELECT substr(COALESCE(published_at,collected_at),1,10) d,
               COUNT(*) total,
               SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) negative
           FROM posts
           WHERE substr(COALESCE(published_at,collected_at),1,10) <= ?
             AND substr(COALESCE(published_at,collected_at),1,10) >= date(?, '-6 days')
             AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}
           GROUP BY d ORDER BY d""",
        (date, date),
    ).fetchall()

    # типы проблем
    issues = conn.execute(
        f"""SELECT issue_type, COUNT(*) cnt,
               SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) neg
           FROM posts WHERE issue_type IS NOT NULL AND {DAY_FILTER}
             AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}
           GROUP BY issue_type ORDER BY neg DESC, cnt DESC""",
        (date,),
    ).fetchall()

    # районы
    districts = conn.execute(
        f"""SELECT district, COUNT(*) cnt,
               SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) neg
           FROM posts WHERE district IS NOT NULL AND {DAY_FILTER}
             AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}
           GROUP BY district ORDER BY cnt DESC LIMIT 8""",
        (date,),
    ).fetchall()

    # все посты дня (для кластеров и выборки)
    posts = conn.execute(
        f"""SELECT title, title_ru, language, source_type, source_name,
               sentiment_label, sentiment_score, summary, officials,
               district, issue_type, url, hokimiyat_related
           FROM posts
           WHERE {DAY_FILTER} AND analyzed_at IS NOT NULL AND {TASHKENT_SCOPE}
             AND duplicate_of IS NULL
           ORDER BY sentiment_score ASC""",
        (date,),
    ).fetchall()

    # комментарии дня
    comments_stats = conn.execute(
        """SELECT COUNT(*) total,
               SUM(CASE WHEN sentiment_label='positive' THEN 1 ELSE 0 END) praise,
               SUM(CASE WHEN sentiment_label='negative' THEN 1 ELSE 0 END) criticism,
               SUM(CASE WHEN sentiment_label='neutral'  THEN 1 ELSE 0 END) neutral,
               SUM(CASE WHEN is_complaint THEN 1 ELSE 0 END) complaints
           FROM comments WHERE substr(collected_at,1,10)=?""",
        (date,),
    ).fetchone()
    comments_stats = dict(comments_stats) if comments_stats else {}

    comment_samples = conn.execute(
        """SELECT author, content, sentiment_label, district, issue_type
           FROM comments
           WHERE substr(collected_at,1,10)=? AND content IS NOT NULL
           ORDER BY CASE sentiment_label WHEN 'negative' THEN 0
                       WHEN 'positive' THEN 1 ELSE 2 END, id DESC
           LIMIT 12""",
        (date,),
    ).fetchall()

    return {
        "stats": stats,
        "platforms": [dict(r) for r in platform_rows],
        "dynamics": [dict(r) for r in dynamics],
        "issues": [dict(r) for r in issues],
        "districts": [dict(r) for r in districts],
        "posts": [dict(r) for r in posts],
        "comments_stats": comments_stats,
        "comment_samples": [dict(r) for r in comment_samples],
    }


def _collect_officials(posts: list[dict]) -> list[dict]:
    names: Counter = Counter()
    contexts: dict[str, str] = {}
    for p in posts:
        if not p.get("officials"):
            continue
        try:
            for o in json.loads(p["officials"]):
                name = (o.get("name") or "").strip()
                if name and name != "?" and len(name) > 2:
                    names[name] += 1
                    if name not in contexts and o.get("context"):
                        contexts[name] = o["context"]
        except (json.JSONDecodeError, TypeError):
            pass
    return [
        {"name": n, "count": c, "context_sample": contexts.get(n, "")}
        for n, c in names.most_common(10)
    ]


def _post_view(p: dict) -> dict:
    """Готовит пост к показу: метка доверия, заголовок, метаданные."""
    tier = tier_of(p.get("source_name", ""), p.get("source_type", ""))
    officials = ""
    if p.get("officials"):
        try:
            officials = ", ".join(
                o.get("name", "") for o in json.loads(p["officials"])
                if o.get("name") and o["name"] != "?"
            )
        except (json.JSONDecodeError, TypeError):
            pass
    title = p.get("title_ru") or p.get("title") or "(без заголовка)"
    return {
        "tier": tier,
        "tier_label": tier_label(tier),
        "platform": p.get("source_type", ""),
        "source_name": p.get("source_name", ""),
        "sentiment_label": p.get("sentiment_label", "neutral"),
        "score": p.get("sentiment_score") or 0.0,
        "title": title,
        "summary": p.get("summary") or "",
        "url": p.get("url") or "",
        "district": p.get("district") or "",
        "issue_type": p.get("issue_type") or "",
        "officials": officials,
        "lang": (p.get("language") or "").lower(),
    }


# ───────────────────────── AI-блоки (с деградацией) ─────────────────────────

def _ai_json(client, model: str, prompt: str) -> dict | None:
    if client is None:
        return None
    try:
        resp = client.messages.create(
            model=model, max_tokens=1500, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        return json.loads(resp.content[0].text)
    except Exception as e:
        logger.warning(f"report_builder AI-блок недоступен, fallback: {e}")
        return None


_EXEC_PROMPT = """Ты — аналитик медиамониторинга хокимията Ташкента. На основе
сводки за день составь EXECUTIVE SUMMARY (резюме для руководства): 3–5 коротких
пунктов на русском. Только факты из данных. ЗАПРЕЩЕНО писать «власти не
отреагировали/молчат» — официальных каналов в данных нет. Неподтверждённое
помечай «по сообщениям соцсетей».

ДАННЫЕ:
Дата: {date}
Всего публикаций: {total}, о хокимияте: {hok}, негатив: {neg} ({neg_pct}%),
позитив: {pos}, комментариев: {comments}, жалоб: {complaints}.
Температура города: {temp}/10 — {temp_level}.
Топ проблем (по негативу): {issues}
Главные негативные заголовки:
{headlines}

Верни СТРОГО JSON: {{"summary": ["пункт 1", "пункт 2", ...]}}"""


def _build_exec_summary(client, model, data, kpi, temp) -> list[str]:
    headlines = "\n".join(
        f"- {p['title'][:120]}" for p in data["posts"][:8]
        if p.get("sentiment_label") == "negative"
    ) or "- (выраженного негатива не выявлено)"
    issues_str = ", ".join(
        f"{_issue_label(r['issue_type'])} ({r['neg']} нег.)" for r in data["issues"][:5]
    ) or "—"
    prompt = _EXEC_PROMPT.format(
        date=kpi["date"] if "date" in kpi else "",
        total=kpi["total"], hok=kpi["hokimiyat"], neg=kpi["negative"],
        neg_pct=kpi["neg_percent"], pos=kpi["positive"],
        comments=kpi["comments"], complaints=kpi["complaints"],
        temp=temp.get("value"), temp_level=temp.get("level"),
        issues=issues_str, headlines=headlines,
    )
    res = _ai_json(client, model, prompt)
    if res and isinstance(res.get("summary"), list) and res["summary"]:
        return [str(x) for x in res["summary"]][:5]
    # детерминированный fallback
    out = [
        f"За {kpi['date']} собрано {kpi['total']} публикаций, из них о хокимияте "
        f"{kpi['hokimiyat']}; негатив {kpi['negative']} ({kpi['neg_percent']}%).",
        f"Температура города {temp.get('value')}/10 — {temp.get('level')}.",
    ]
    if data["issues"]:
        top = data["issues"][0]
        out.append(
            f"Наибольший негатив — тема «{_issue_label(top['issue_type'])}» "
            f"({top['neg']} негативных из {top['cnt']})."
        )
    if kpi["complaints"]:
        out.append(f"В комментариях зафиксировано {kpi['complaints']} жалоб горожан.")
    return out


_REC_PROMPT = """Ты — советник хокимията Ташкента по городскому управлению.
Для каждой темы предложи ЧЕРНОВИК рекомендации (проект, требует утверждения):
профильное ведомство, реалистичный срок, измеримый целевой показатель (KPI) и
одно предложение сути. НЕ выдумывай статистику и события — опирайся на тип
проблемы. Текст на русском.

ТЕМЫ (issue_type → число публикаций / из них негатив):
{issues}

Верни СТРОГО JSON-объект, ключ = issue_type, значение =
{{"org": "...", "deadline": "...", "kpi": "...", "text": "..."}}."""


def _build_recommendation(issue: str, ai_recs: dict) -> dict:
    rec = (ai_recs or {}).get(issue) or {}
    return {
        "org": rec.get("org") or ISSUE_DEPARTMENTS.get(issue, ISSUE_DEPARTMENTS["other"]),
        "deadline": rec.get("deadline") or "30 дней",
        "kpi": rec.get("kpi") or "снизить долю негативных упоминаний по теме за неделю",
        "text": rec.get("text") or (
            f"Проработать обращения по теме «{_issue_label(issue)}», "
            f"назначить ответственного и публично сообщить о принятых мерах."
        ),
        "is_draft": True,
    }


# ───────────────────────── главный сборщик ─────────────────────────

def build_report_data(
    date: str | None = None,
    period: str = "am",
    model: str = "claude-haiku-4-5",
    use_ai: bool = True,
    max_clusters: int = 5,
    posts_sample_size: int = 20,
) -> dict | None:
    """Собирает полную структуру одного отчёта (RU). period: 'am' | 'pm'.

    Замечание о временно́м окне: для прототипа берётся ВЕСЬ день (date).
    Боевые джобы 08:00/17:30 должны сужать окно (am = прошл.вечер→утро,
    pm = рабочий день) — это TODO, не влияет на структуру данных.
    """
    if date is None:
        date = datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d")

    conn = get_connection()
    try:
        data = _gather_raw(conn, date)
    finally:
        conn.close()

    stats = data["stats"]
    total = stats.get("total") or 0
    if not total:
        logger.info(f"build_report_data: нет данных за {date}")
        return None

    neg = stats.get("negative") or 0
    kpi = {
        "date": date,
        "total": total,
        "hokimiyat": stats.get("hokimiyat") or 0,
        "negative": neg,
        "positive": stats.get("positive") or 0,
        "neutral": stats.get("neutral") or 0,
        "sources": stats.get("sources") or 0,
        "comments": data["comments_stats"].get("total") or 0,
        "complaints": data["comments_stats"].get("complaints") or 0,
        "neg_percent": round(neg / total * 100) if total else 0,
    }

    temp = compute_city_temperature({
        "total": total, "negative": neg, "avg_sent": stats.get("avg_sent"),
        "comments_total": kpi["comments"], "complaints": kpi["complaints"],
        "severe_count": stats.get("severe_count") or 0,
    })
    # breakdown как список dict (для перевода и единого рендера)
    temp_view = {
        "value": temp.get("value"), "level": temp.get("level"),
        "emoji": temp.get("emoji"), "bar": temp.get("bar"),
        "breakdown": [{"label": l, "val": v} for l, v in temp.get("breakdown", [])],
    }

    client = ClaudeCliClient() if use_ai else None
    ai_recs = {}
    if use_ai:
        issues_str = "\n".join(
            f"- {r['issue_type']}: {r['cnt']} публ. / {r['neg']} нег."
            for r in data["issues"][:max_clusters]
        )
        ai_recs = _ai_json(client, model, _REC_PROMPT.format(issues=issues_str)) or {}

    # кластеры: топ типов проблем + доказательная база (посты темы)
    clusters = []
    posts_by_issue: dict[str, list] = {}
    for p in data["posts"]:
        posts_by_issue.setdefault(p.get("issue_type") or "other", []).append(p)
    for r in data["issues"][:max_clusters]:
        issue = r["issue_type"]
        evidence = [
            _post_view(p) for p in posts_by_issue.get(issue, [])
            if p.get("sentiment_label") == "negative"
        ][:4] or [_post_view(p) for p in posts_by_issue.get(issue, [])][:4]
        clusters.append({
            "issue_type": issue,
            "label": _issue_label(issue),
            "count": r["cnt"],
            "neg_count": r["neg"],
            "evidence": evidence,
            "recommendation": _build_recommendation(issue, ai_recs),
            "world_examples": examples_for(issue),
        })

    exec_summary = _build_exec_summary(client, model, data, kpi, temp) if use_ai else \
        _build_exec_summary(None, model, data, {**kpi}, temp)

    # выборка постов: приоритет хокимият + негатив, затем остальные
    posts_sorted = sorted(
        data["posts"],
        key=lambda p: (0 if p.get("hokimiyat_related") else 1, p.get("sentiment_score") or 0),
    )
    posts_sample = [_post_view(p) for p in posts_sorted[:posts_sample_size]]

    comment_samples = [
        {"author": c.get("author") or "Аноним", "content": (c.get("content") or "").strip(),
         "label": c.get("sentiment_label") or "neutral"}
        for c in data["comment_samples"] if (c.get("content") or "").strip()
    ]

    return {
        "meta": {
            "date": date,
            "period": period,
            "period_label": PERIOD_LABELS.get(period, period),
            "generated_at": datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d %H:%M"),
            "window_label": f"данные за {date} (весь день)",
        },
        "kpi": kpi,
        "temperature": temp_view,
        "executive_summary": exec_summary,
        "platform_sentiment": [
            {"platform": r["source_type"], "pos": r["pos"] or 0,
             "neu": r["neu"] or 0, "neg": r["neg"] or 0, "total": r["total"] or 0}
            for r in data["platforms"]
        ],
        "dynamics": data["dynamics"],
        "issue_clusters": clusters,
        "officials": _collect_officials(data["posts"]),
        "districts": data["districts"],
        "comments": {
            "total": kpi["comments"],
            "praise": data["comments_stats"].get("praise") or 0,
            "criticism": data["comments_stats"].get("criticism") or 0,
            "neutral": data["comments_stats"].get("neutral") or 0,
            "complaints": kpi["complaints"],
            "samples": comment_samples,
        },
        "posts_sample": posts_sample,
    }
