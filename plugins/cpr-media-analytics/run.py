#!/usr/bin/env python3
"""CLI для CPR Analytics.

Использование:
    python run.py collect              # собрать RSS
    python run.py analyze              # анализ тональности
    python run.py pipeline             # полный цикл
    python run.py stats                # статистика за сегодня
    python run.py posts [--negative]   # показать собранные посты
"""
import argparse
import logging
import os
import sys
from pathlib import Path

# Добавляем корень проекта в sys.path
PROJECT_DIR = Path(__file__).parent
sys.path.insert(0, str(PROJECT_DIR))

# Загружаем .env
env_file = PROJECT_DIR / ".env"
if env_file.exists():
    for line in env_file.read_text().strip().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

from src.storage.database import (
    init_db, get_daily_stats, get_unreported_posts, get_unanalyzed_posts,
    get_comments_stats, get_top_commenters,
)
from src.scheduler import (
    run_collect, run_collect_rss, run_collect_web, run_collect_telegram,
    run_collect_facebook,
    run_analyze, run_collect_comments, run_analyze_comments,
    run_pipeline, run_report, run_full_monitor, run_quick_update, run_focus,
    run_collect_social, run_collect_tg_comments, run_report_v2,
)


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _print_collected(posts):
    print(f"\nСобрано новых постов: {len(posts)}")
    for p in posts[:15]:
        print(f"  • {p['source_name']}: {p['title'][:70]}")
    if len(posts) > 15:
        print(f"  ... и ещё {len(posts) - 15}")


def cmd_collect(args):
    init_db()
    _print_collected(run_collect())


def cmd_collect_rss(args):
    init_db()
    _print_collected(run_collect_rss())


def cmd_collect_web(args):
    init_db()
    _print_collected(run_collect_web())


def cmd_collect_telegram(args):
    init_db()
    _print_collected(run_collect_telegram())


def cmd_collect_social(args):
    """Сбор Instagram + YouTube (Apify, платный)."""
    init_db()
    _print_collected(run_collect_social())


def cmd_collect_tg_comments(args):
    """Сбор комментариев из linked-чатов Telegram (userbot, бесплатно)."""
    init_db()
    res = run_collect_tg_comments()
    print(f"Собрано TG-комментариев: {len(res)}")


def cmd_report_v2(args):
    """Новый отчёт v2 (RU+UZ HTML + рекомендации) → Telegram-канал."""
    init_db()
    res = run_report_v2(period=getattr(args, "period", "am"))
    print(f"report-v2 [{getattr(args,'period','am')}]: {res}")


def cmd_collect_facebook(args):
    init_db()
    _print_collected(run_collect_facebook())


def cmd_telegram_auth(args):
    import asyncio
    from src.collectors.telegram_collector import telegram_auth
    asyncio.run(telegram_auth())


def cmd_analyze(args):
    init_db()
    results = run_analyze()
    print(f"\nПроанализировано: {len(results)}")
    for r in results[:10]:
        emoji = {"negative": "🔴", "neutral": "⚪", "positive": "🟢"}.get(
            r.get("sentiment_label", ""), "⚪"
        )
        score = r.get("sentiment_score") or 0
        print(f"  {emoji} [{score:+.1f}] {r['title'][:60]}")


def cmd_collect_comments(args):
    init_db()
    result = run_collect_comments()
    print(f"\nСобрано комментариев: {result['total_comments']} из {result['total_posts']} постов")


def cmd_analyze_comments(args):
    init_db()
    results = run_analyze_comments()
    print(f"\nПроанализировано комментариев к {len(results)} постам")
    for r in results:
        sentiment = r.get("overall_sentiment", "?")
        total = r.get("total", 0)
        summary = r.get("summary", "")
        print(f"  [{sentiment}] {total} комментариев — {summary[:80]}")


def cmd_comments_stats(args):
    init_db()
    stats = get_comments_stats()
    print(f"\n💬 Статистика комментариев:")
    print(f"  Всего:             {stats.get('total', 0)}")
    print(f"  Уникальных авторов:{stats.get('unique_authors', 0)}")
    print(f"  Проанализировано:  {stats.get('analyzed', 0)}")
    print(f"  Негативных:        {stats.get('negative', 0)}")
    print(f"  Позитивных:        {stats.get('positive', 0)}")
    print(f"  Жалобы:            {stats.get('complaints', 0)}")
    print(f"  Вопросы:           {stats.get('questions', 0)}")
    print(f"  Предложения:       {stats.get('suggestions', 0)}")
    print(f"  Постов с комм.:    {stats.get('posts_with_comments', 0)}")

    print(f"\n👥 Топ комментаторов:")
    for t in get_top_commenters(10):
        neg = t.get('negative', 0)
        pos = t.get('positive', 0)
        compl = t.get('complaints', 0)
        flags = []
        if neg: flags.append(f"🔴{neg}")
        if pos: flags.append(f"🟢{pos}")
        if compl: flags.append(f"⚠️{compl} жалоб")
        flag_str = f" ({', '.join(flags)})" if flags else ""
        print(f"  {t['author']:25s} {t['total']:3d} комм.{flag_str}")


def cmd_update(args):
    init_db()
    result = run_quick_update()
    if result:
        print(f"\n✅ Обновление завершено:")
        print(f"  Новых постов:  {result['new_posts']}")
        print(f"  Анализ:        {result['analyzed']}")
        print(f"  Хокимият:      {result['hokimiyat']}")
        print(f"  Негатив:       {result['negative']}")
        print(f"  Комментариев:  {result['comments']}")


def cmd_focus(args):
    init_db()
    report = run_focus(args.query, focus_type=args.type, mode=args.mode)
    if report:
        print("\n" + report[:2000])
        if len(report) > 2000:
            print(f"\n... (ещё {len(report) - 2000} символов, отправлены в Telegram)")


def cmd_monitor(args):
    init_db()
    results = run_full_monitor()
    print(f"\n🔄 Мониторинг завершён:")
    print(f"  Собрано:       {results.get('collected', 0)}")
    print(f"  Дубликатов:    {results.get('duplicates', 0)}")
    print(f"  Анализ:        {results.get('analyzed', 0)}")
    print(f"  Комментариев:  {results.get('comments', 0)}")
    print(f"  Отправлено TG: {results.get('sent', 0)}")
    print(f"  Отчёт:         {'отправлен' if results.get('report_sent') else 'нет данных'}")
    stats = results.get("stats", {})
    print(f"\n📊 Итого за сегодня:")
    print(f"  Постов:    {stats.get('total', 0)}")
    print(f"  Хокимият:  {stats.get('hokimiyat', 0)}")
    print(f"  Негатив:   {stats.get('negative', 0)}")


def cmd_pipeline(args):
    init_db()
    run_pipeline(bot_token=args.bot_token, chat_id=args.chat_id)


def cmd_stats(args):
    init_db()
    stats = get_daily_stats()
    unanalyzed = get_unanalyzed_posts()
    unreported = get_unreported_posts()
    print(f"\n📊 Статистика за сегодня:")
    print(f"  Всего постов:      {stats['total']}")
    print(f"  Негативных:        {stats['negative']}")
    print(f"  Хокимият:          {stats.get('hokimiyat', 0)}")
    print(f"  Источников:        {stats['sources']}")
    print(f"  Без анализа:       {len(unanalyzed)}")
    print(f"  Не отправлено:     {len(unreported)}")


def cmd_deprecated(args):
    print(
        "Эта команда больше не работает. Анализ публикаций перенесён в AmirAI "
        "(NanoClaw агент @amirai_cpr_bot). Используй чат с ним вместо `python run.py …`. "
        "Cron `com.cpr.update` сам запускает `collect` каждые 4ч — этого достаточно для пайплайна.",
        file=__import__('sys').stderr,
    )
    __import__('sys').exit(1)


def cmd_reporter_setup(args):
    import asyncio
    from src.delivery.reporter import get_bot_updates
    bot_token = os.environ.get("REPORTER_BOT_TOKEN", "")
    if not bot_token:
        print("Ошибка: REPORTER_BOT_TOKEN не задан в .env")
        return
    print(f"Проверяем бота-репортера...")
    asyncio.run(get_bot_updates(bot_token))


def cmd_report(args):
    init_db()
    run_report()


def cmd_posts(args):
    init_db()
    posts = get_unreported_posts()
    if args.negative:
        posts = [p for p in posts if p.get("is_negative")]
    if not posts:
        print("Нет постов")
        return
    print(f"\nПосты ({len(posts)}):\n")
    for p in posts[:30]:
        label = p.get("sentiment_label", "?")
        score = p.get("sentiment_score")
        score_str = f" [{score:+.1f}]" if score is not None else ""
        print(f"  [{label}{score_str}] {p['source_name']}")
        print(f"    {p['title']}")
        if p.get("url"):
            print(f"    {p['url']}")
        print()


def main():
    parser = argparse.ArgumentParser(description="CPR Analytics — мониторинг медиа")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("collect", help="Собрать все источники (RSS + web)")
    sub.add_parser("collect-rss", help="Собрать только RSS")
    sub.add_parser("collect-web", help="Собрать только web-скрейпинг")
    sub.add_parser("collect-telegram", help="Собрать из Telegram-каналов")
    sub.add_parser("collect-facebook", help="Собрать посты из Facebook (Apify, платный)")
    sub.add_parser("collect-social", help="Собрать Instagram + YouTube (Apify, платный)")
    sub.add_parser("collect-tg-comments", help="Собрать комментарии из linked-чатов Telegram")
    p_rv2 = sub.add_parser("report-v2", help="Новый отчёт v2 (RU+UZ HTML + рекомендации) → Telegram")
    p_rv2.add_argument("--period", default="am", choices=["am", "pm"], help="am — утро (вчера), pm — вечер (сегодня)")
    sub.add_parser("telegram-auth", help="Авторизация Telethon (один раз)")
    sub.add_parser("analyze", help="Анализ тональности")
    sub.add_parser("collect-comments", help="Собрать комментарии (gazeta.uz)")
    sub.add_parser("analyze-comments", help="Анализ комментариев (метаданные)")
    sub.add_parser("comments-stats", help="Статистика комментариев и авторов")
    sub.add_parser("monitor", help="Полный цикл: сбор → анализ → Telegram → отчёт")
    sub.add_parser("update", help="Быстрое обновление: сбор + анализ + статистика в канал")

    p_focus = sub.add_parser("focus", help="Фокус-отчёт по теме/персоне/району")
    p_focus.add_argument("query", help="Тема, имя, район или тип проблемы")
    p_focus.add_argument("--type", default="topic",
                          choices=["topic", "person", "district", "issue"],
                          help="Тип фокуса (default: topic)")
    p_focus.add_argument("--mode", default="short",
                          choices=["short", "detailed"],
                          help="short — только БД (быстро), detailed — с research через поисковики")

    p_pipeline = sub.add_parser("pipeline", help="Полный цикл (legacy)")
    p_pipeline.add_argument("--bot-token", default=None)
    p_pipeline.add_argument("--chat-id", default=None)

    sub.add_parser("stats", help="Статистика")

    sub.add_parser("bot", help="Запустить Telegram-бот для команды аналитиков")
    sub.add_parser("reporter-setup", help="Узнать chat_id для бота-репортера")
    sub.add_parser("report", help="Отправить посты о хокимияте в канал репортера")

    p_posts = sub.add_parser("posts", help="Показать посты")
    p_posts.add_argument("--negative", action="store_true", help="Только негативные")

    args = parser.parse_args()
    setup_logging(args.verbose)

    commands = {
        "collect": cmd_collect,
        "collect-rss": cmd_collect_rss,
        "collect-web": cmd_collect_web,
        "collect-telegram": cmd_collect_telegram,
        "collect-facebook": cmd_collect_facebook,
        "collect-social": cmd_collect_social,
        "collect-tg-comments": cmd_collect_tg_comments,
        "report-v2": cmd_report_v2,
        "telegram-auth": cmd_telegram_auth,
        "collect-comments": cmd_collect_comments,
        "comments-stats": cmd_comments_stats,
        "stats": cmd_stats,
        "posts": cmd_posts,
        "reporter-setup": cmd_reporter_setup,
        # Data-layer analysis runs in this Python pipeline (cron); reporting
        # (monitor/report/focus) is handled by AmirAI reading the DB.
        "analyze": cmd_analyze,
        "analyze-comments": cmd_analyze_comments,
        "monitor": cmd_deprecated,
        "update": cmd_deprecated,
        "focus": cmd_deprecated,
        "pipeline": cmd_deprecated,
        "bot": cmd_deprecated,
        "report": cmd_deprecated,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
