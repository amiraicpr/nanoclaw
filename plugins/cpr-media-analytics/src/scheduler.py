"""Оркестратор: сбор → анализ → доставка."""
import asyncio
import logging
import yaml
from datetime import datetime
from pathlib import Path

from src.collectors.utils import TZ_TASHKENT
from src.storage.database import init_db, get_daily_stats, get_unreported_posts, find_and_mark_duplicates
from src.collectors.rss_collector import collect_all_rss
from src.collectors.web_scraper import collect_all_web
# Старый Telethon-коллектор отключён — сессия отозвана Telegram'ом ("two IPs").
# Используем userbot-bridge через @amiraicpr (MTKruto in NanoClaw).
from src.collectors.telegram_collector_userbot import collect_all_telegram
from src.collectors.facebook_apify import collect_facebook
from src.collectors.facebook_groups_apify import collect_facebook_groups
from src.analysis.sentiment import analyze_new_posts
from src.collectors.comments import collect_all_comments
from src.analysis.comments_analysis import analyze_all_comments
from src.delivery.telegram_bot import send_new_posts, format_daily_digest, send_message
from src.delivery.reporter import send_hokimiyat_reports, send_all_summaries, send_message as send_tg, send_long_message
from src.analysis.hokimiyat_report import generate_daily_report, generate_post_list_message
from src.analysis.focus_report import (
    generate_short_focus_report, generate_detailed_focus_report, generate_sources_block,
)
from src.research.topic_research import research_topic, fetch_and_ingest
# Новые направления: соцсети (IG/YT через Apify) + комментарии TG + отчёт v2.
from src.collectors.instagram_apify import collect_instagram
from src.collectors.youtube_apify import collect_youtube
from src.collectors.telegram_comments_userbot import collect_all_telegram_comments
from src.delivery.report_delivery import deliver_report

logger = logging.getLogger(__name__)
CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


def run_collect():
    """Собирает новости из всех источников (RSS + web + Telegram)."""
    config = load_config()
    init_db()
    all_new = []

    new_rss = collect_all_rss(config.get("rss_sources", []))
    all_new.extend(new_rss)

    new_web = collect_all_web(config.get("web_sources", []))
    all_new.extend(new_web)

    new_tg = []
    tg_channels = config.get("telegram_channels", [])
    if tg_channels:
        try:
            new_tg = collect_all_telegram(tg_channels)
            all_new.extend(new_tg)
        except Exception as e:
            logger.error(f"Telegram сбор упал: {e}")

    # Facebook collection is NOT part of the 4-hourly collect — it's
    # paid per result via Apify and the budget only fits ~1 run/day.
    # The com.cpr.facebook launchd job calls run_collect_facebook() once
    # a day instead.

    # Дедупликация
    dupes = find_and_mark_duplicates()
    if dupes:
        logger.info(f"Найдено дубликатов: {dupes}")

    # Сбор комментариев gazeta.uz (cron-режим, без AI-анализа)
    new_comments = 0
    try:
        comments_result = collect_all_comments() or {}
        new_comments = comments_result.get("total_comments", 0)
    except Exception as e:
        logger.error(f"Сбор комментариев упал: {e}")

    logger.info(
        f"Собрано новых постов: {len(all_new)} "
        f"(RSS: {len(new_rss)}, Web: {len(new_web)}, TG: {len(new_tg)}); "
        f"комментариев: {new_comments}"
    )
    return all_new


def run_collect_facebook():
    """Собирает посты из Facebook (Apify): поиск по ключевикам + группы.

    Отдельная функция вместо включения в run_collect — FB-сбор платный
    (Apify pay-per-result) и в бюджет $5/мес помещается только ~1 раз
    в день. Вызывается отдельным launchd com.cpr.facebook.

    Запускает оба коллектора по очереди: keyword-search (danek/...) и
    groups-scraper (apify/...). Каждый может быть выключен независимо
    через config (enabled: false).
    """
    init_db()
    results: list[dict] = []
    try:
        results.extend(collect_facebook())
    except Exception as e:
        logger.error(f"Facebook keyword-search упал: {e}")
    try:
        results.extend(collect_facebook_groups())
    except Exception as e:
        logger.error(f"Facebook groups-scrape упал: {e}")
    dupes = find_and_mark_duplicates()
    if dupes:
        logger.info(f"FB: найдено дубликатов: {dupes}")
    logger.info(f"FB: собрано новых постов: {len(results)}")
    return results


def run_collect_rss():
    """Собирает только из RSS."""
    config = load_config()
    init_db()
    return collect_all_rss(config.get("rss_sources", []))


def run_collect_web():
    """Собирает только через web-скрейпинг."""
    config = load_config()
    init_db()
    return collect_all_web(config.get("web_sources", []))


def run_collect_telegram():
    """Собирает только из Telegram-каналов."""
    config = load_config()
    init_db()
    channels = config.get("telegram_channels", [])
    if not channels:
        logger.warning("Нет Telegram-каналов в config.yaml")
        return []
    return collect_all_telegram(channels)


def run_analyze(model: str | None = None):
    """Анализирует тональность новых постов."""
    config = load_config()
    if model is None:
        model = config.get("analysis", {}).get("model", "claude-3-haiku-20240307")
    results = analyze_new_posts(model=model)
    logger.info(f"Проанализировано: {len(results)}")
    return results


def run_collect_comments():
    """Собирает комментарии с gazeta.uz."""
    init_db()
    return collect_all_comments()


def run_analyze_comments(model: str | None = None):
    """Анализирует тональность комментариев."""
    config = load_config()
    if model is None:
        model = config.get("analysis", {}).get("model", "claude-3-haiku-20240307")
    return analyze_all_comments(model=model)


async def run_deliver(bot_token: str, chat_id: str):
    """Отправляет новые посты в Telegram."""
    await send_new_posts(bot_token, chat_id)


async def run_digest(bot_token: str, chat_id: str):
    """Отправляет ежедневный дайджест."""
    stats = get_daily_stats()
    posts = get_unreported_posts()
    text = format_daily_digest(stats, posts)
    await send_message(bot_token, chat_id, text)


def run_report():
    """Отправляет посты о хокимияте в канал репортера."""
    import os
    config = load_config()
    reporter_cfg = config.get("reporter", {})

    bot_token = os.environ.get(reporter_cfg.get("bot_token_env", "REPORTER_BOT_TOKEN"), "")
    chat_id = reporter_cfg.get("chat_id", "")
    keywords = reporter_cfg.get("keywords", [])

    if not bot_token:
        logger.error("Reporter: REPORTER_BOT_TOKEN не задан")
        return
    if not chat_id:
        logger.error("Reporter: chat_id не задан в config.yaml → reporter → chat_id")
        return

    init_db()
    asyncio.run(send_hokimiyat_reports(bot_token, chat_id, keywords))


def run_collect_social():
    """Сбор Instagram + YouTube через Apify (платно, отдельный launchd)."""
    init_db()
    results: list[dict] = []
    try:
        results.extend(collect_instagram())
    except Exception as e:
        logger.error(f"Instagram collect упал: {e}")
    try:
        results.extend(collect_youtube())
    except Exception as e:
        logger.error(f"YouTube collect упал: {e}")
    dupes = find_and_mark_duplicates()
    if dupes:
        logger.info(f"Social: дубликатов: {dupes}")
    logger.info(f"Social: собрано новых постов: {len(results)}")
    return results


def run_collect_tg_comments():
    """Сбор комментариев из linked discussion-чатов TG (userbot, бесплатно).
    Запускать ПОСЛЕ сбора постов — комменты мапятся к постам по external_id."""
    config = load_config()
    if not config.get("telegram_comments", {}).get("enabled", False):
        return []
    init_db()
    return collect_all_telegram_comments(config.get("telegram_channels", []))


def run_report_v2(period: str = "am"):
    """Новый отчётный слой v2 (RU+UZ HTML + рекомендации) → Telegram-канал.
    am (08:00) берёт ВЧЕРАШНИЙ полный день; pm (17:30) — сегодня (день в процессе).
    Опц. report_chat_id в config→reports_v2 переопределяет канал доставки."""
    import os
    from datetime import timedelta
    config = load_config()
    rep = config.get("reports_v2", {})
    if not rep.get("enabled", False):
        logger.info("reports_v2 выключен в config")
        return
    reporter_cfg = config.get("reporter", {})
    bot_token = os.environ.get(reporter_cfg.get("bot_token_env", "REPORTER_BOT_TOKEN"), "")
    chat_id = rep.get("report_chat_id") or reporter_cfg.get("chat_id", "")
    if not bot_token or not chat_id:
        logger.error("report_v2: нет REPORTER_BOT_TOKEN или chat_id")
        return
    now = datetime.now(TZ_TASHKENT)
    date = (now - timedelta(days=1)).strftime("%Y-%m-%d") if period == "am" \
        else now.strftime("%Y-%m-%d")
    init_db()
    return asyncio.run(deliver_report(
        bot_token, chat_id, date=date, period=period,
        model=rep.get("model", "claude-haiku-4-5"),
        public_base_url=rep.get("public_base_url") or None,
        languages=tuple(rep.get("languages", ["ru", "uz"])),
    ))


def run_pipeline(bot_token: str | None = None, chat_id: str | None = None):
    """Полный пайплайн: сбор → анализ → доставка."""
    logger.info("=== Запуск пайплайна ===")

    # 1. Сбор
    new_posts = run_collect()

    # 2. Анализ
    if new_posts:
        run_analyze()

    # 3. Доставка (основной канал)
    if bot_token and chat_id:
        asyncio.run(run_deliver(bot_token, chat_id))

    # 4. Репортер (канал хокимията)
    try:
        run_report()
    except Exception as e:
        logger.error(f"Reporter: ошибка — {e}")

    logger.info("=== Пайплайн завершён ===")


def run_full_monitor():
    """Полный цикл мониторинга: сбор → анализ → публикация саммари → отчёт по хокимияту."""
    import os
    config = load_config()
    init_db()

    bot_token = os.environ.get(
        config.get("reporter", {}).get("bot_token_env", "REPORTER_BOT_TOKEN"), ""
    )
    chat_id = config.get("reporter", {}).get("chat_id", "")

    if not bot_token or not chat_id:
        logger.error("Monitor: REPORTER_BOT_TOKEN или chat_id не настроены")
        return {"error": "no bot config"}

    logger.info("=== MONITOR: Полный цикл мониторинга ===")
    results = {}

    # 1. Сбор публикаций
    logger.info("--- Шаг 1: Сбор публикаций ---")
    new_rss = collect_all_rss(config.get("rss_sources", []))
    new_web = collect_all_web(config.get("web_sources", []))
    all_new = new_rss + new_web
    dupes = find_and_mark_duplicates()
    results["collected"] = len(all_new)
    results["duplicates"] = dupes
    logger.info(f"  Собрано: {len(all_new)} (RSS: {len(new_rss)}, Web: {len(new_web)}, дубли: {dupes})")

    # 2. Анализ публикаций
    logger.info("--- Шаг 2: Анализ публикаций ---")
    model = config.get("analysis", {}).get("model", "claude-3-haiku-20240307")
    analyzed = analyze_new_posts(model=model)
    results["analyzed"] = len(analyzed)
    logger.info(f"  Проанализировано: {len(analyzed)}")

    # 3. Комментарии
    logger.info("--- Шаг 3: Комментарии ---")
    comments_result = collect_all_comments()
    results["comments"] = comments_result.get("total_comments", 0)
    if results["comments"] > 0:
        analyze_all_comments(model=model)

    # 4. Публикация саммари в Telegram
    logger.info("--- Шаг 4: Публикация саммари ---")
    sent = asyncio.run(send_all_summaries(bot_token, chat_id))
    results["sent"] = sent
    logger.info(f"  Отправлено в Telegram: {sent}")

    # 5. Список публикаций о хокимияте + ежедневный отчёт
    logger.info("--- Шаг 5: Ежедневный отчёт ---")

    async def _send_reports():
        # Сначала список публикаций со ссылками
        post_list = generate_post_list_message()
        if post_list:
            await send_tg(bot_token, chat_id, post_list)
            await asyncio.sleep(3)

        # Затем аналитический отчёт с "температурой города"
        report = generate_daily_report(model=model)
        if report:
            ok = await send_tg(bot_token, chat_id, report)
            return ok
        return False

    report_ok = asyncio.run(_send_reports())
    results["report_sent"] = report_ok
    logger.info(f"  Отчёт отправлен: {report_ok}")

    # Итог
    stats = get_daily_stats()
    results["stats"] = stats
    logger.info(f"=== MONITOR завершён: {stats.get('total', 0)} постов, {stats.get('hokimiyat', 0)} хокимият, {stats.get('negative', 0)} негатив ===")
    return results


def run_quick_update():
    """Быстрое обновление: сбор + анализ + краткая статистика в канал.
    Используется для cron каждые 4 часа. Не отправляет саммари каждой публикации.
    """
    import os
    config = load_config()
    init_db()

    bot_token = os.environ.get(
        config.get("reporter", {}).get("bot_token_env", "REPORTER_BOT_TOKEN"), ""
    )
    chat_id = config.get("reporter", {}).get("chat_id", "")

    if not bot_token or not chat_id:
        logger.error("Update: REPORTER_BOT_TOKEN или chat_id не настроены")
        return

    logger.info("=== UPDATE: Быстрое обновление базы ===")
    timestamp = datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d %H:%M")

    # 1. Сбор
    new_rss = collect_all_rss(config.get("rss_sources", []))
    new_web = collect_all_web(config.get("web_sources", []))
    new_tg = []
    tg_channels = config.get("telegram_channels", [])
    if tg_channels:
        try:
            new_tg = collect_all_telegram(tg_channels)
        except Exception as e:
            logger.error(f"Telegram сбор упал: {e}")
    all_new = new_rss + new_web + new_tg
    dupes = find_and_mark_duplicates()

    # 2. Анализ
    model = config.get("analysis", {}).get("model", "claude-3-haiku-20240307")
    analyzed = analyze_new_posts(model=model)

    # 3. Комментарии (только если есть новые посты)
    new_comments = 0
    if all_new:
        comments_result = collect_all_comments()
        new_comments = comments_result.get("total_comments", 0)
        if new_comments > 0:
            analyze_all_comments(model=model)

    # 4. Подсчёт что появилось интересного
    hokimiyat_new = sum(1 for p in analyzed if p.get("hokimiyat_related"))
    negative_new = sum(1 for p in analyzed if p.get("is_negative"))

    # 5. Отправка статистики в канал
    stats = get_daily_stats()
    msg_lines = [
        f"🔄 <b>Обновление базы — {timestamp}</b>",
        "",
        f"📥 Собрано новых: <b>{len(all_new)}</b>",
        f"  RSS: {len(new_rss)} | Web: {len(new_web)} | TG: {len(new_tg)} | Дубли: {dupes}",
        f"🧠 Проанализировано: <b>{len(analyzed)}</b>",
    ]
    if hokimiyat_new:
        msg_lines.append(f"🏛 О хокимияте: <b>{hokimiyat_new}</b>")
    if negative_new:
        msg_lines.append(f"⚠️ Негативных: <b>{negative_new}</b>")
    if new_comments:
        msg_lines.append(f"💬 Новых комментариев: <b>{new_comments}</b>")
    msg_lines.extend([
        "",
        f"📊 <i>Всего за сегодня: {stats.get('total', 0)} постов, "
        f"{stats.get('hokimiyat', 0)} хокимият, {stats.get('negative', 0)} негатив</i>",
    ])
    msg = "\n".join(msg_lines)

    asyncio.run(send_tg(bot_token, chat_id, msg))
    logger.info(f"=== UPDATE завершён: +{len(all_new)} постов, +{new_comments} комм. ===")
    return {
        "new_posts": len(all_new),
        "analyzed": len(analyzed),
        "hokimiyat": hokimiyat_new,
        "negative": negative_new,
        "comments": new_comments,
    }


def run_focus(focus: str, focus_type: str = "topic", mode: str = "short"):
    """Генерирует фокусный отчёт и отправляет в канал.

    mode:
        short — только поиск в БД, быстрый отчёт
        detailed — research через поисковики → загрузка статей → анализ → детальный отчёт
    """
    import os
    config = load_config()
    init_db()

    bot_token = os.environ.get(
        config.get("reporter", {}).get("bot_token_env", "REPORTER_BOT_TOKEN"), ""
    )
    chat_id = config.get("reporter", {}).get("chat_id", "")
    model = config.get("analysis", {}).get("model", "claude-3-haiku-20240307")

    logger.info(f"=== FOCUS [{mode}]: {focus_type}={focus} ===")

    new_count = 0
    keywords: list[str] = []

    if mode == "detailed":
        # 1. Research — поиск в поисковиках
        logger.info("--- Research: поиск в DuckDuckGo и Yandex ---")
        research_result = research_topic(focus, limit=20)
        keywords = research_result.get("keywords", [])
        search_urls = research_result.get("urls", [])

        if search_urls:
            snippets = {r["url"]: r.get("snippet", "") for r in research_result["results"]}
            # 2. Ingest — загружаем новые статьи в БД
            logger.info(f"--- Ingest: загрузка {len(search_urls)} URL ---")
            new_posts = fetch_and_ingest(search_urls, snippets)
            new_count = len(new_posts)

            # 3. Анализируем новые посты (если есть)
            if new_count > 0:
                logger.info(f"--- Анализ {new_count} новых публикаций ---")
                analyze_new_posts(model=model)

    # 4. Генерируем отчёт
    if mode == "detailed":
        report = generate_detailed_focus_report(
            focus, focus_type, model=model,
            new_count=new_count, keywords=keywords,
        )
    else:
        report = generate_short_focus_report(focus, focus_type, model=model)

    if not report:
        logger.error("Не удалось сгенерировать фокус-отчёт")
        return None

    # 5. Отправка в Telegram
    if bot_token and chat_id:
        async def _send():
            await send_long_message(bot_token, chat_id, report)
            # В detailed режиме добавляем блок источников
            if mode == "detailed":
                sources = generate_sources_block(focus, focus_type)
                if sources:
                    await asyncio.sleep(2)
                    await send_long_message(bot_token, chat_id, sources)

        asyncio.run(_send())
        logger.info("Фокус-отчёт отправлен")

    return report
