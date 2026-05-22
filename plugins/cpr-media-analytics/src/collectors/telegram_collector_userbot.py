"""Telegram-сбор через NanoClaw userbot (MTKruto, Node).

Замена `telegram_collector.py` (Telethon) — старая сессия была отозвана из-за
"two IPs" ошибки. Перевыпускать Telethon-сессию на каждой смене сети нерабочий
путь, поэтому весь Telegram I/O теперь идёт через выделенный userbot-аккаунт
@amiraicpr, который живёт в MTKruto StorageLocalStorage. Этот модуль вызывает
TypeScript-скрипт через subprocess и парсит JSON.

Контракт скрипта см. `~/nanoclaw/plugins/telegram-userbot/scripts/collect-for-cpr.ts`.
"""
import json
import logging
import os
import subprocess
from pathlib import Path

from src.storage.database import insert_post

logger = logging.getLogger(__name__)

NANOCLAW_DIR = Path(os.environ.get(
    "NANOCLAW_DIR",
    os.path.expanduser("~/nanoclaw"),
))
SCRIPT = NANOCLAW_DIR / "plugins" / "telegram-userbot" / "scripts" / "collect-for-cpr.ts"


def collect_all_telegram(channels: list[dict]) -> list[dict]:
    """Запускает userbot-скрипт, парсит JSON, вставляет посты в БД.

    Совместима по сигнатуре со старой `telegram_collector.collect_all_telegram`.
    Принимает каналы в формате config.yaml (`{name, username, id?}`),
    возвращает список вставленных постов.
    """
    if not SCRIPT.exists():
        logger.error(f"Userbot collector script not found: {SCRIPT}")
        return []

    payload = json.dumps(channels)
    logger.info(f"Userbot collect: {len(channels)} channels via {SCRIPT}")
    try:
        result = subprocess.run(
            ["pnpm", "exec", "tsx", str(SCRIPT),
             "--limit", "50", "--max-age-days", "2"],
            input=payload,
            capture_output=True,
            text=True,
            cwd=str(NANOCLAW_DIR),
            timeout=180,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.error("Userbot collect timed out after 180s")
        return []
    except Exception as e:
        logger.error(f"Userbot collect failed to spawn: {e}")
        return []

    # Userbot script logs progress to stderr; mirror at debug level.
    for line in (result.stderr or "").splitlines():
        if line.strip():
            logger.info(line)

    if result.returncode != 0:
        logger.error(f"Userbot collect exited with code {result.returncode}")
        return []

    try:
        posts = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        logger.error(f"Userbot collect: invalid JSON ({e}), first 200 chars: {result.stdout[:200]!r}")
        return []

    inserted = []
    for post in posts:
        if insert_post(post):
            inserted.append(post)

    logger.info(f"Telegram (userbot): {len(inserted)} новых из {len(posts)} собранных, по {len(channels)} каналам")
    return inserted
