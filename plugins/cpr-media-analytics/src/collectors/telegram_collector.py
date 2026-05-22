"""Telegram-мониторинг каналов через Telethon (MTProto user API)."""
import asyncio
import os
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

from telethon import TelegramClient
from telethon.tl.types import Message, PeerChannel
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.errors import ChannelPrivateError, InviteHashExpiredError, UserAlreadyParticipantError

from src.storage.database import insert_post

logger = logging.getLogger(__name__)
TZ_TASHKENT = timezone(timedelta(hours=5))
# Session lives outside the project dir so it can't be mounted into the AmirAI
# container alongside cpr_analytics.db (Telethon session = Telegram user-impersonation
# credential, must not be agent-reachable). Override with TELETHON_SESSION env var.
SESSION_PATH = os.environ.get(
    "TELETHON_SESSION",
    os.path.expanduser("~/.cpr-secrets/telegram"),
)


def make_client(api_id: int | None = None, api_hash: str | None = None) -> TelegramClient:
    if api_id is None:
        api_id = int(os.environ.get("TELEGRAM_API_ID", "0"))
    if api_hash is None:
        api_hash = os.environ.get("TELEGRAM_API_HASH", "")
    if not api_id or not api_hash:
        raise ValueError(
            "TELEGRAM_API_ID и TELEGRAM_API_HASH должны быть заданы в .env\n"
            "Получить: https://my.telegram.org → API development tools"
        )
    return TelegramClient(SESSION_PATH, api_id, api_hash)


def message_to_post(message: Message, source_name: str) -> dict | None:
    """Конвертирует Telethon Message в dict для insert_post."""
    text = message.text or message.raw_text or ""
    if not text or len(text) < 10:
        return None

    channel_id = message.chat_id
    lines = text.split("\n", 1)
    title = lines[0][:150]

    # URL поста
    url = ""
    chat = message.chat
    if hasattr(chat, "username") and chat.username:
        url = f"https://t.me/{chat.username}/{message.id}"

    published_at = None
    if message.date:
        published_at = message.date.astimezone(TZ_TASHKENT).isoformat()

    return {
        "source_type": "telegram",
        "source_name": source_name,
        "external_id": f"tg_{channel_id}_{message.id}",
        "title": title,
        "content": text,
        "url": url,
        "category": None,
        "image_url": None,
        "published_at": published_at,
        "language": "",
    }


async def collect_channel_history(
    client: TelegramClient,
    channel: dict,
    limit: int = 50,
    max_age_days: int = 2,
) -> list[dict]:
    """Собирает последние сообщения из канала.

    max_age_days ограничивает глубину бэкфилла. Без этого Telethon при первом
    подключении к редко обновляемому каналу затягивает архив за 2018-2021 год,
    который потом загрязняет дневной отчёт. Cron каждые 4 часа → 2 дня
    запасом достаточно.
    """
    entity_ref = channel.get("id") or channel.get("username")
    name = channel["name"]

    try:
        entity = await client.get_entity(entity_ref)
    except Exception as e:
        logger.error(f"  Не удалось найти канал {name} ({entity_ref}): {e}")
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)

    new_posts = []
    skipped_old = 0
    # iter_messages идёт от новых к старым, так что break при первом старом
    # сообщении корректно завершает обход.
    async for message in client.iter_messages(entity, limit=limit):
        if message.date and message.date < cutoff:
            skipped_old += 1
            break
        post = message_to_post(message, name)
        if post and insert_post(post):
            new_posts.append(post)

    if skipped_old:
        logger.info(f"  {name}: {len(new_posts)} новых сообщений (старше {max_age_days}д — отброшено)")
    else:
        logger.info(f"  {name}: {len(new_posts)} новых сообщений")
    return new_posts


async def collect_all_telegram_async(channels: list[dict]) -> list[dict]:
    """Подключается и собирает сообщения из всех каналов."""
    client = make_client()
    await client.start()

    # Prefetch всех диалогов — кэширует entity по ID
    # Без этого get_entity(-1001...) падает с "Could not find the input entity"
    logger.info("Загрузка списка диалогов Telegram (prefetch)...")
    try:
        dialogs = await client.get_dialogs(limit=None)
        logger.info(f"Закэшировано {len(dialogs)} диалогов")
    except Exception as e:
        logger.warning(f"Не удалось загрузить диалоги: {e}")

    all_new = []
    not_found = []
    for channel in channels:
        try:
            new = await collect_channel_history(client, channel)
            all_new.extend(new)
        except Exception as e:
            logger.error(f"Ошибка сбора {channel['name']}: {e}")

    await client.disconnect()
    logger.info(f"Telegram: собрано {len(all_new)} новых сообщений из {len(channels)} каналов")
    return all_new


def collect_all_telegram(channels: list[dict]) -> list[dict]:
    """Синхронная обёртка для CLI."""
    return asyncio.run(collect_all_telegram_async(channels))


async def telegram_auth():
    """Интерактивная авторизация Telethon. Запускается один раз."""
    client = make_client()
    print("Авторизация в Telegram...")
    print("Введите номер телефона и код из Telegram.")
    await client.start()
    me = await client.get_me()
    print(f"\nУспешно! Авторизован как: {me.first_name} (@{me.username or '?'})")
    print(f"Сессия сохранена: {SESSION_PATH}.session")
    await client.disconnect()
