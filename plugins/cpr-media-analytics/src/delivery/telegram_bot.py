import httpx
import logging

from src.storage.database import get_unreported_posts, mark_reported

logger = logging.getLogger(__name__)

SENTIMENT_EMOJI = {
    "negative": "\u26a0\ufe0f",
    "neutral": "\u2139\ufe0f",
    "positive": "\u2705",
}


def format_post(post: dict) -> str:
    emoji = SENTIMENT_EMOJI.get(post.get("sentiment_label", ""), "\u2139\ufe0f")
    score = post.get("sentiment_score")
    score_str = f" ({score:+.1f})" if score is not None else ""

    source = post.get("source_name", "")
    category = post.get("category", "")
    cat_str = f" | {category}" if category else ""

    title = post.get("title", "Без заголовка")
    url = post.get("url", "")
    summary = post.get("summary", "")

    lines = [
        f"{emoji} <b>{title}</b>{score_str}",
        f"\U0001f4f0 {source}{cat_str}",
    ]
    if summary:
        lines.append(f"\n{summary}")
    if url:
        lines.append(f'\n<a href="{url}">\u0427\u0438\u0442\u0430\u0442\u044c</a>')

    return "\n".join(lines)


def format_daily_digest(stats: dict, posts: list[dict]) -> str:
    lines = [
        "<b>\U0001f4ca \u0415\u0436\u0435\u0434\u043d\u0435\u0432\u043d\u044b\u0439 \u0434\u0430\u0439\u0434\u0436\u0435\u0441\u0442 CPR Analytics</b>",
        "",
        f"\u0412\u0441\u0435\u0433\u043e \u043f\u0443\u0431\u043b\u0438\u043a\u0430\u0446\u0438\u0439: {stats.get('total', 0)}",
        f"\u041d\u0435\u0433\u0430\u0442\u0438\u0432\u043d\u044b\u0445: {stats.get('negative', 0)}",
        f"\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432: {stats.get('sources', 0)}",
        "",
    ]
    if posts:
        neg = [p for p in posts if p.get("is_negative")]
        if neg:
            lines.append("<b>\u26a0\ufe0f \u041d\u0435\u0433\u0430\u0442\u0438\u0432\u043d\u044b\u0435:</b>")
            for p in neg[:10]:
                title = p.get("title", "")[:60]
                url = p.get("url", "")
                lines.append(f'\u2022 <a href="{url}">{title}</a>')
            lines.append("")

    return "\n".join(lines)


async def send_message(bot_token: str, chat_id: str, text: str):
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            url,
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )
        if resp.status_code != 200:
            logger.error(f"\u041e\u0448\u0438\u0431\u043a\u0430 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0438 Telegram: {resp.text}")
        return resp.json()


async def send_new_posts(bot_token: str, chat_id: str):
    """Отправляет все неотправленные посты в Telegram."""
    posts = get_unreported_posts()
    if not posts:
        logger.info("\u041d\u0435\u0442 \u043d\u043e\u0432\u044b\u0445 \u043f\u043e\u0441\u0442\u043e\u0432 \u0434\u043b\u044f \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0438")
        return

    sent_ids = []
    for post in posts:
        text = format_post(post)
        await send_message(bot_token, chat_id, text)
        sent_ids.append(post["id"])

    mark_reported(sent_ids)
    logger.info(f"\u041e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u043e {len(sent_ids)} \u043f\u043e\u0441\u0442\u043e\u0432 \u0432 Telegram")
