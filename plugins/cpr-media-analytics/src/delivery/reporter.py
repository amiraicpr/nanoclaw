"""Репортер — отправка саммари публикаций в Telegram-канал."""
import json
import asyncio
import httpx
import logging

from src.display import display_title, lang_tag
from src.storage.database import get_unreported_for_channel, mark_reported_to_channel

logger = logging.getLogger(__name__)

SENTIMENT_EMOJI = {
    "negative": "\u26a0\ufe0f",
    "neutral": "\u2139\ufe0f",
    "positive": "\u2705",
}

ISSUE_EMOJI = {
    "corruption": "\U0001f4b0",
    "infrastructure": "\U0001f6e3\ufe0f",
    "utilities": "\U0001f4a7",
    "transport": "\U0001f68c",
    "construction": "\U0001f3d7\ufe0f",
    "ecology": "\U0001f333",
    "safety": "\U0001f6a8",
    "healthcare": "\U0001f3e5",
    "education": "\U0001f393",
    "budget": "\U0001f4ca",
}

URGENCY_EMOJI = {
    "critical": "🚨",
    "high": "🔴",
    "medium": "🟠",
    "low": "🟡",
}

URGENCY_LABEL = {
    "critical": "критично",
    "high": "высокая",
    "medium": "средняя",
    "low": "низкая",
}

ACTION_TYPE_LABEL = {
    "comment_reply": "ответ в комментариях",
    "official_post": "официальный пост",
    "press_release": "пресс-релиз",
    "monitor": "наблюдение",
    "no_action": "без реакции",
}


def format_post_summary(post: dict) -> str:
    """Форматирует саммари одного поста для Telegram."""
    label = post.get("sentiment_label", "neutral")
    emoji = SENTIMENT_EMOJI.get(label, "\u2139\ufe0f")
    score = post.get("sentiment_score")
    score_str = f" ({score:+.1f})" if score is not None else ""

    source = post.get("source_name", "")
    source_type = post.get("source_type", "")
    source_emoji = "\U0001f4f1" if source_type == "telegram" else "\U0001f4f0"  # 📱 или 📰
    category = post.get("category", "")
    cat_str = f" | {category}" if category else ""

    title = display_title(post) or "Без заголовка"
    lang = lang_tag(post)
    url = post.get("url", "")
    summary = post.get("summary", "")

    # Issue type
    issue = post.get("issue_type")
    issue_str = ""
    if issue:
        ie = ISSUE_EMOJI.get(issue, "\U0001f4cc")
        issue_str = f" {ie} {issue}"

    # Чиновники
    officials_str = ""
    officials = post.get("officials")
    if officials:
        try:
            offs = json.loads(officials) if isinstance(officials, str) else officials
            names = [f"{o.get('name', '?')}" for o in offs if o.get("name") and o["name"] != "?"]
            if names:
                officials_str = f"\n\U0001f464 {', '.join(names[:3])}"
        except (json.JSONDecodeError, TypeError):
            pass

    # Район
    district = post.get("district")
    district_str = f"\n\U0001f4cd {district}" if district else ""

    # Теги
    tags = []
    if post.get("hokimiyat_related"):
        tags.append("#хокимият")
    if post.get("is_tashkent_city"):
        tags.append("#Ташкент")
    if district:
        tags.append(f"#{district.replace(' ', '_')}")
    if issue:
        tags.append(f"#{issue}")
    tags_str = f"\n{' '.join(tags)}" if tags else ""

    lines = [
        f"{emoji} {lang}<b>{title}</b>{score_str}{issue_str}",
        f"{source_emoji} {source}{cat_str}",
    ]
    if summary:
        lines.append(f"\n{summary}")
    if officials_str:
        lines.append(officials_str)
    if district_str:
        lines.append(district_str)
    if url:
        lines.append(f'\n<a href="{url}">Читать</a>')
    if tags_str:
        lines.append(tags_str)

    pr_block = format_pr_recommendation(post)
    if pr_block:
        lines.append("\n" + pr_block)

    return "\n".join(lines)


def format_pr_recommendation(post: dict) -> str:
    """Форматирует блок PR-рекомендации для одной публикации."""
    if not post.get("pr_action_required"):
        return ""

    urgency = post.get("pr_urgency") or "medium"
    urgency_emoji = URGENCY_EMOJI.get(urgency, "🟠")
    urgency_label = URGENCY_LABEL.get(urgency, urgency)

    action_type = post.get("pr_action_type") or "monitor"
    action_label = ACTION_TYPE_LABEL.get(action_type, action_type)

    rec_raw = post.get("pr_recommendation")
    rec: dict = {}
    if rec_raw:
        try:
            rec = json.loads(rec_raw) if isinstance(rec_raw, str) else rec_raw
        except (json.JSONDecodeError, TypeError):
            rec = {}

    lines = [
        f"━━━━━━━━━━━━━━━━━━━━",
        f"⚡ <b>Требуется реакция PR</b> {urgency_emoji} <i>срочность: {urgency_label}</i>",
        f"🎯 Тип реакции: <b>{action_label}</b>",
    ]

    key_points = rec.get("key_points") or []
    if key_points:
        lines.append("\n<b>Что объяснить / опровергнуть:</b>")
        for kp in key_points[:5]:
            lines.append(f"  • {kp}")

    draft = (rec.get("draft_response") or "").strip()
    if draft:
        lines.append(f"\n<b>Черновик ответа:</b>\n<i>{draft}</i>")

    return "\n".join(lines)


def split_long_message(text: str, max_chars: int = 3800) -> list[str]:
    """Разбивает длинное сообщение на части, сохраняя структуру.
    Граница — по двойному переносу, затем по одиночному.
    """
    if len(text) <= max_chars:
        return [text]

    parts = []
    current = ""

    # Сначала пробуем делить по двойному переносу (блоки)
    blocks = text.split("\n\n")
    for block in blocks:
        # Если блок сам по себе длиннее лимита — делим по строкам
        if len(block) > max_chars:
            if current:
                parts.append(current.rstrip())
                current = ""
            for line in block.split("\n"):
                if len(current) + len(line) + 1 > max_chars:
                    if current:
                        parts.append(current.rstrip())
                    current = line + "\n"
                else:
                    current += line + "\n"
            continue

        # Обычный блок
        if len(current) + len(block) + 2 > max_chars:
            parts.append(current.rstrip())
            current = block + "\n\n"
        else:
            current += block + "\n\n"

    if current.strip():
        parts.append(current.rstrip())

    return parts


async def send_long_message(bot_token: str, chat_id: str, text: str) -> int:
    """Отправляет длинное сообщение в несколько частей."""
    parts = split_long_message(text)
    sent = 0
    for i, part in enumerate(parts):
        ok = await send_message(bot_token, chat_id, part)
        if ok:
            sent += 1
        if i < len(parts) - 1:
            await asyncio.sleep(2)
    return sent


async def send_message(bot_token: str, chat_id: str, text: str) -> bool:
    """Отправляет сообщение через Telegram Bot API. Возвращает True при успехе."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            data = resp.json()
            if data.get("ok"):
                return True
            logger.error(f"Telegram API: {data.get('description', resp.text[:200])}")
            return False
    except Exception as e:
        logger.error(f"Ошибка отправки: {e}")
        return False


async def send_all_summaries(bot_token: str, chat_id: str, channel_name: str = "monitor"):
    """Отправляет саммари каждой новой проанализированной публикации.
    Гарантирует однократную отправку через reporter_log.
    Соблюдает Telegram rate limit (20 msg/min для каналов).
    """
    all_posts = get_unreported_for_channel(channel_name)
    if not all_posts:
        logger.info("Reporter: нет новых постов для проверки")
        return 0

    # В канал идут ТОЛЬКО публикации, которые:
    # 1. Требуют реакции PR-команды (pr_action_required=1)
    # 2. Про ГОРОД Ташкент (is_tashkent_city=1) — не область, не другие города
    # 3. Не дубликаты
    posts = [
        p for p in all_posts
        if p.get("pr_action_required")
        and not p.get("duplicate_of")
        and p.get("is_tashkent_city")
    ]

    # Остальные помечаем как просмотренные, чтобы не проверять повторно
    skipped = [p for p in all_posts if p not in posts]
    if skipped:
        mark_reported_to_channel([p["id"] for p in skipped], channel_name)

    if not posts:
        logger.info(
            f"Reporter: из {len(all_posts)} постов ни один не требует PR-реакции"
        )
        return 0

    # Сортируем по срочности: critical → high → medium → low
    urgency_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    posts.sort(key=lambda p: urgency_order.get(p.get("pr_urgency") or "medium", 2))

    logger.info(f"Reporter: {len(posts)} постов требуют PR-реакции из {len(all_posts)}")

    sent = 0
    for post in posts:
        text = format_post_summary(post)

        # Retry при rate limit (429)
        for attempt in range(3):
            ok = await send_message(bot_token, chat_id, text)
            if ok:
                mark_reported_to_channel([post["id"]], channel_name)
                sent += 1
                break
            else:
                # Ждём перед retry (Telegram просит 15-20 секунд)
                wait = 10 * (attempt + 1)
                logger.warning(f"Reporter: retry через {wait}с...")
                await asyncio.sleep(wait)
        else:
            # 3 попытки не удались — остальные отправим в следующий раз
            logger.warning(f"Reporter: остановка после {sent} постов (rate limit)")
            break

        # Пауза между сообщениями: ~3 секунды = 20 msg/min
        await asyncio.sleep(3)

    logger.info(f"Reporter: отправлено {sent} из {len(posts)} постов")
    return sent


async def send_hokimiyat_reports(bot_token: str, chat_id: str, keywords: list[str]):
    """Отправляет релевантные посты о хокимияте (обратная совместимость)."""
    posts = get_unreported_for_channel("hokimiyat")
    if not posts:
        logger.info("Hokimiyat reporter: нет новых постов")
        return

    relevant = [p for p in posts if _is_hokimiyat_related(p, keywords)]
    sent = 0
    for post in relevant:
        text = format_post_summary(post)
        ok = await send_message(bot_token, chat_id, text)
        if ok:
            sent += 1
            await asyncio.sleep(0.5)

    mark_reported_to_channel([p["id"] for p in posts], "hokimiyat")
    logger.info(f"Hokimiyat: отправлено {sent} из {len(relevant)} релевантных ({len(posts)} всего)")


def _is_hokimiyat_related(post: dict, keywords: list[str]) -> bool:
    text = f"{post.get('title', '')} {post.get('content', '')}".lower()
    return any(kw.lower() in text for kw in keywords)


async def get_bot_updates(bot_token: str):
    """Получает обновления бота для определения chat_id каналов."""
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url)
        data = resp.json()

    if not data.get("ok"):
        print(f"Ошибка: {data}")
        return

    results = data.get("result", [])
    if not results:
        print("Нет обновлений. Убедитесь что:")
        print("  1. Бот добавлен в канал как администратор")
        print("  2. В канал отправлено хотя бы одно сообщение после добавления бота")
        return

    seen = set()
    print("\nНайденные чаты:\n")
    for update in results:
        for key in ("message", "channel_post", "my_chat_member"):
            msg = update.get(key)
            if msg and "chat" in msg:
                chat = msg["chat"]
                cid = chat["id"]
                if cid in seen:
                    continue
                seen.add(cid)
                title = chat.get("title", chat.get("username", "—"))
                chat_type = chat.get("type", "?")
                print(f"  Chat ID: {cid}")
                print(f"  Название: {title}")
                print(f"  Тип: {chat_type}")
                print()
