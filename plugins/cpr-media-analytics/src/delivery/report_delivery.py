"""Доставка нового двухязычного отчёта в Telegram-канал.

Логика (по ТЗ заказчика):
  1) собрать data → отрендерить RU и UZ HTML-файлы на диск
     (data/reports/YYYY-MM-DD-<am|pm>-<ru|uz>.html);
  2) отправить СЖАТЫЙ telegram-пост (краткая версия) — RU, при наличии
     публичного URL под ним кнопка «Открыть отчёт»;
  3) переслать ОБА HTML-файла отдельными сообщениями-документами (RU и UZ)
     с краткой подписью о содержимом.

Этот модуль НИЧЕГО не правит в общих файлах — он самодостаточен и
вызывается из scheduler.py сниппетом (см. отчёт).
"""
import logging
from pathlib import Path

import httpx

from src.analysis.report_builder import build_report_data
from src.analysis.report_translator import translate_report
from src.delivery.html_report import write_report

logger = logging.getLogger(__name__)

TG_API = "https://api.telegram.org/bot{token}/{method}"

_EMOJI_TEMP = {"city": "🌡"}


def build_compact_post(data: dict, lang: str = "ru") -> str:
    """Сжатый Telegram-пост (HTML parse_mode). Краткая версия отчёта."""
    k = data["kpi"]
    t = data["temperature"]
    meta = data["meta"]
    if lang == "uz":
        head = (f"📊 <b>Toshkent media monitoringi</b>\n"
                f"🗓 {meta['date']} · {meta['period_label']}")
        kpis = (f"Nashrlar: <b>{k['total']}</b> · Hokimlik: <b>{k['hokimiyat']}</b>\n"
                f"Salbiy: <b>{k['negative']}</b> ({k['neg_percent']}%) · "
                f"Izohlar: <b>{k['comments']}</b>")
        temp = f"🌡 Shahar harorati: <b>{t['value']}/10</b> — {t['level']} {t['emoji']}"
        top = "🧩 <b>Asosiy muammolar:</b>"
        exec_lbl = "📝 <b>Qisqacha:</b>"
    else:
        head = (f"📊 <b>Медиамониторинг Ташкента</b>\n"
                f"🗓 {meta['date']} · {meta['period_label']}")
        kpis = (f"Публикаций: <b>{k['total']}</b> · О хокимияте: <b>{k['hokimiyat']}</b>\n"
                f"Негатив: <b>{k['negative']}</b> ({k['neg_percent']}%) · "
                f"Комментариев: <b>{k['comments']}</b>")
        temp = f"🌡 Температура города: <b>{t['value']}/10</b> — {t['level']} {t['emoji']}"
        top = "🧩 <b>Ключевые проблемы:</b>"
        exec_lbl = "📝 <b>Кратко:</b>"

    lines = [head, "", kpis, temp, ""]
    if data.get("executive_summary"):
        lines.append(exec_lbl)
        for s in data["executive_summary"][:3]:
            lines.append(f"• {s}")
        lines.append("")
    lines.append(top)
    for cl in data["issue_clusters"][:5]:
        lines.append(f"🔴 {cl['label']} — {cl['count']} ({cl['neg_count']} нег.)")
    return "\n".join(lines)


async def _send_message(client, token, chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    r = await client.post(TG_API.format(token=token, method="sendMessage"), json=payload)
    data = r.json()
    if not data.get("ok"):
        logger.error(f"sendMessage: {data.get('description')}")
    return data.get("ok", False)


async def _send_document(client, token, chat_id, path: Path, caption: str):
    with open(path, "rb") as f:
        files = {"document": (path.name, f, "text/html")}
        data = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}
        r = await client.post(
            TG_API.format(token=token, method="sendDocument"), data=data, files=files,
        )
    ok = r.json().get("ok", False)
    if not ok:
        logger.error(f"sendDocument {path.name}: {r.text[:200]}")
    return ok


def _public_url(base_url: str | None, path: Path) -> str | None:
    if not base_url:
        return None
    return base_url.rstrip("/") + "/" + path.name


async def deliver_report(
    bot_token: str,
    chat_id: str,
    date: str | None = None,
    period: str = "am",
    model: str = "claude-haiku-4-5",
    public_base_url: str | None = None,
    languages: tuple[str, ...] = ("ru", "uz"),
    use_ai: bool = True,
) -> dict:
    """Полный цикл: build → render RU/UZ → отправка поста + файлов.

    public_base_url — если есть публичный доступ к data/reports (напр.
    через nginx/Cloudflare Tunnel), под постом появится URL-кнопка
    «Открыть отчёт». Иначе пользователь открывает присланные HTML-файлы.
    """
    data = build_report_data(date=date, period=period, model=model, use_ai=use_ai)
    if not data:
        logger.info("deliver_report: нет данных")
        return {"sent": False, "reason": "no_data"}

    files: dict[str, Path] = {}
    files["ru"] = write_report(data, "ru")

    if "uz" in languages:
        uz_data, ok = translate_report(data, model=model)
        uz_data["meta"]["translation_ok"] = ok
        files["uz"] = write_report(uz_data, "uz")

    async with httpx.AsyncClient(timeout=60.0) as client:
        # 1) сжатый пост (RU) + опц. URL-кнопка
        ru_url = _public_url(public_base_url, files["ru"])
        markup = None
        if ru_url:
            buttons = [[{"text": "📂 Открыть отчёт (RU)", "url": ru_url}]]
            uz_url = _public_url(public_base_url, files.get("uz")) if files.get("uz") else None
            if uz_url:
                buttons.append([{"text": "📂 Hisobotni ochish (UZ)", "url": uz_url}])
            markup = {"inline_keyboard": buttons}
        await _send_message(client, bot_token, chat_id, build_compact_post(data, "ru"), markup)

        # 2) HTML-файлы отдельными сообщениями с подписью
        captions = {
            "ru": f"📄 <b>Подробный отчёт (RU)</b> — {data['meta']['date']} "
                  f"{data['meta']['period_label']}\nДиаграммы, кластеры проблем, "
                  f"рекомендации, выборка публикаций. Печатается в PDF.",
            "uz": f"📄 <b>Batafsil hisobot (UZ)</b> — {data['meta']['date']} "
                  f"{data['meta']['period_label']}\nDiagrammalar, muammo klasterlari, "
                  f"tavsiyalar, nashrlar tanlovi. PDF'ga chop etiladi.",
        }
        sent_files = []
        for lang in languages:
            if lang in files:
                if await _send_document(client, bot_token, chat_id, files[lang], captions[lang]):
                    sent_files.append(lang)

    return {"sent": True, "files": {k: str(v) for k, v in files.items()},
            "sent_files": sent_files, "public_url": ru_url}
