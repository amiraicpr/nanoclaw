"""Рендер data-словаря отчёта в профессиональный HTML-файл (RU или UZ).

Дизайн: фирменный, печатается в PDF (CSS @media print), открывается на
телефоне и компьютере. Диаграммы — inline SVG (без внешних зависимостей и
CDN: надёжно офлайн и при печати в PDF). Статические подписи интерфейса
берутся из LABELS[lang], весь контент — из data-словаря (RU или уже
переведённого на UZ через report_translator).
"""
import html
import math
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
REPORTS_DIR = Path(__file__).resolve().parents[2] / "data" / "reports"

# Палитра
C_POS, C_NEU, C_NEG = "#22c55e", "#94a3b8", "#ef4444"
C_ACCENT = "#0e7490"

PLATFORM_NAMES = {
    "rss": "RSS / СМИ", "web": "Веб-сайты", "telegram": "Telegram",
    "facebook": "Facebook", "research": "Поиск (research)",
}

# Двуязычные подписи интерфейса (контент приходит уже на нужном языке).
LABELS = {
    "ru": {
        "report_title": "Медиамониторинг Ташкента",
        "subtitle": "Аналитический отчёт для хокимията",
        "generated": "Сформировано",
        "window": "Период данных",
        "exec_summary": "Резюме для руководства",
        "kpi_total": "Публикаций", "kpi_hok": "О хокимияте",
        "kpi_neg": "Негатив", "kpi_pos": "Позитив", "kpi_sources": "Источников",
        "kpi_comments": "Комментариев", "kpi_complaints": "Жалоб",
        "temperature": "Температура города",
        "sentiment_overall": "Тональность за день",
        "platform_sentiment": "Платформа × тональность",
        "dynamics": "Динамика за 7 дней",
        "dyn_total": "всего", "dyn_neg": "негатив",
        "clusters": "Ключевые проблемы (кластеры)",
        "evidence": "Доказательная база",
        "recommendation": "Рекомендация",
        "rec_draft": "проект — требует утверждения руководством",
        "rec_org": "Ведомство", "rec_deadline": "Срок", "rec_kpi": "Целевой показатель",
        "world_examples": "Мировые примеры (проверяемые источники)",
        "source": "Источник",
        "comments_analysis": "Анализ комментариев горожан",
        "c_praise": "Похвала", "c_criticism": "Критика", "c_neutral": "Нейтрально",
        "c_complaints": "жалоб",
        "officials": "Упомянутые лица", "districts": "Районы",
        "posts_sample": "Выборка публикаций",
        "mentions": "упоминаний", "neg_short": "нег.",
        "pos": "позитив", "neu": "нейтрально", "neg": "негатив",
        "trust_note": "Метки доверия источника: 🟢 офиц./проверяемо · "
                      "🟡 блогер/эксперт (мнение) · 🔴 непроверенный",
        "footer": "CPR Media Analytics · отчёт носит аналитический характер; "
                  "неподтверждённые сигналы помечены и требуют проверки.",
        "no_data": "нет данных",
        "lang_name": "Русский",
    },
    "uz": {
        "report_title": "Toshkent media monitoringi",
        "subtitle": "Hokimlik uchun tahliliy hisobot",
        "generated": "Shakllantirildi",
        "window": "Ma'lumotlar davri",
        "exec_summary": "Rahbariyat uchun rezyume",
        "kpi_total": "Nashrlar", "kpi_hok": "Hokimlik haqida",
        "kpi_neg": "Salbiy", "kpi_pos": "Ijobiy", "kpi_sources": "Manbalar",
        "kpi_comments": "Izohlar", "kpi_complaints": "Shikoyatlar",
        "temperature": "Shahar harorati",
        "sentiment_overall": "Kun davomidagi kayfiyat",
        "platform_sentiment": "Platforma × kayfiyat",
        "dynamics": "7 kunlik dinamika",
        "dyn_total": "jami", "dyn_neg": "salbiy",
        "clusters": "Asosiy muammolar (klasterlar)",
        "evidence": "Dalil bazasi",
        "recommendation": "Tavsiya",
        "rec_draft": "loyiha — rahbariyat tasdig‘ini talab qiladi",
        "rec_org": "Idora", "rec_deadline": "Muddat", "rec_kpi": "Maqsadli ko‘rsatkich",
        "world_examples": "Jahon amaliyoti (tekshiriladigan manbalar)",
        "source": "Manba",
        "comments_analysis": "Fuqarolar izohlari tahlili",
        "c_praise": "Maqtov", "c_criticism": "Tanqid", "c_neutral": "Neytral",
        "c_complaints": "shikoyat",
        "officials": "Tilga olingan shaxslar", "districts": "Tumanlar",
        "posts_sample": "Nashrlar tanlovi",
        "mentions": "marta", "neg_short": "salb.",
        "pos": "ijobiy", "neu": "neytral", "neg": "salbiy",
        "trust_note": "Manba ishonch belgilari: 🟢 rasmiy/tekshiriladigan · "
                      "🟡 bloger/ekspert (fikr) · 🔴 tekshirilmagan",
        "footer": "CPR Media Analytics · hisobot tahliliy xususiyatga ega; "
                  "tasdiqlanmagan signallar belgilangan va tekshirishni talab qiladi.",
        "no_data": "ma'lumot yo‘q",
        "lang_name": "O‘zbekcha (lotin)",
    },
}

TIER_BADGE = {"A": "🟢", "B": "🟡", "C": "🔴"}
SENT_DOT = {"positive": "🟢", "neutral": "⚪", "negative": "🔴"}


# ───────────────────────── inline SVG диаграммы ─────────────────────────

def _donut(pos: int, neu: int, neg: int, size: int = 160) -> str:
    total = pos + neu + neg
    if total == 0:
        return ""
    r, cx, cy = size / 2 - 14, size / 2, size / 2
    circ = 2 * math.pi * r
    segs, offset, parts = [(pos, C_POS), (neu, C_NEU), (neg, C_NEG)], 0.0, []
    for val, color in segs:
        frac = val / total
        dash = frac * circ
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" '
            f'stroke-width="22" stroke-dasharray="{dash:.2f} {circ - dash:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
        )
        offset += dash
    neg_pct = round(neg / total * 100)
    return (
        f'<svg viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
        f'role="img" class="chart">{"".join(parts)}'
        f'<text x="{cx}" y="{cy-2}" text-anchor="middle" class="donut-num">{neg_pct}%</text>'
        f'<text x="{cx}" y="{cy+16}" text-anchor="middle" class="donut-lbl">негатив</text>'
        f'</svg>'
    )


def _platform_bars(rows: list[dict]) -> str:
    if not rows:
        return ""
    W, rowh, gap, lblw = 460, 26, 12, 120
    H = len(rows) * (rowh + gap) + 10
    bars = []
    for i, r in enumerate(rows):
        y = i * (rowh + gap) + 4
        total = max(r["total"], 1)
        name = PLATFORM_NAMES.get(r["platform"], r["platform"])
        x = lblw
        bars.append(f'<text x="0" y="{y+rowh/2+4}" class="bar-lbl">{html.escape(name)}</text>')
        for val, color in [(r["pos"], C_POS), (r["neu"], C_NEU), (r["neg"], C_NEG)]:
            w = (val / total) * (W - lblw - 36)
            if w > 0:
                bars.append(
                    f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{rowh}" '
                    f'fill="{color}" rx="2"/>'
                )
                if w > 22:
                    bars.append(
                        f'<text x="{x + w/2:.1f}" y="{y+rowh/2+4}" text-anchor="middle" '
                        f'class="bar-val">{val}</text>'
                    )
                x += w
        bars.append(f'<text x="{x+4:.1f}" y="{y+rowh/2+4}" class="bar-tot">{r["total"]}</text>')
    return (f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}" class="chart">'
            f'{"".join(bars)}</svg>')


def _dynamics_line(rows: list[dict]) -> str:
    if len(rows) < 2:
        return ""
    W, H, pad = 460, 180, 32
    xs = [r["d"][5:] for r in rows]
    totals = [r["total"] or 0 for r in rows]
    negs = [r["negative"] or 0 for r in rows]
    mx = max(totals + [1])
    n = len(rows)
    def pts(series):
        out = []
        for i, v in enumerate(series):
            x = pad + i * (W - 2 * pad) / (n - 1)
            y = H - pad - (v / mx) * (H - 2 * pad)
            out.append(f"{x:.1f},{y:.1f}")
        return " ".join(out)
    labels = "".join(
        f'<text x="{pad + i*(W-2*pad)/(n-1):.1f}" y="{H-10}" text-anchor="middle" '
        f'class="ax">{xs[i]}</text>' for i in range(n)
    )
    return (
        f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}" class="chart">'
        f'<polyline fill="none" stroke="{C_ACCENT}" stroke-width="2.5" points="{pts(totals)}"/>'
        f'<polyline fill="none" stroke="{C_NEG}" stroke-width="2.5" points="{pts(negs)}"/>'
        f'{labels}'
        f'<text x="{pad}" y="16" class="ax">макс {mx}</text>'
        f'</svg>'
    )


def render_report(data: dict, lang: str = "ru") -> str:
    """Рендерит data-словарь в HTML-строку на нужном языке."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "j2"]),
    )
    env.filters["platform_name"] = lambda p: PLATFORM_NAMES.get(p, p)
    tpl = env.get_template("report.html.j2")
    k = data["kpi"]
    charts = {
        "donut": _donut(k["positive"], k["neutral"], k["negative"]),
        "platforms": _platform_bars(data["platform_sentiment"]),
        "dynamics": _dynamics_line(data["dynamics"]),
    }
    return tpl.render(
        d=data, L=LABELS.get(lang, LABELS["ru"]), lang=lang,
        charts=charts, TIER_BADGE=TIER_BADGE, SENT_DOT=SENT_DOT,
        C_POS=C_POS, C_NEU=C_NEU, C_NEG=C_NEG,
    )


def write_report(data: dict, lang: str = "ru", out_dir: Path | None = None) -> Path:
    """Рендерит и СОХРАНЯЕТ HTML-файл. Возвращает путь.

    Путь: data/reports/YYYY-MM-DD-<am|pm>-<ru|uz>.html
    """
    out_dir = out_dir or REPORTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = data["meta"]
    path = out_dir / f"{meta['date']}-{meta['period']}-{lang}.html"
    path.write_text(render_report(data, lang), encoding="utf-8")
    return path
