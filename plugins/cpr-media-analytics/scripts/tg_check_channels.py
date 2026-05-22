"""Проверяет, что user-аккаунт подписан на все Telegram-каналы из config.yaml."""
import asyncio
import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_DIR))

env_file = PROJECT_DIR / ".env"
if env_file.exists():
    for line in env_file.read_text().strip().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

import yaml
from src.collectors.telegram_collector import make_client


async def main():
    config = yaml.safe_load((PROJECT_DIR / "config.yaml").read_text())
    channels = config.get("telegram_channels", [])

    client = make_client()
    await client.connect()
    if not await client.is_user_authorized():
        print("Не авторизован. Запусти tg_auth_step.py request/signin")
        return

    me = await client.get_me()
    print(f"Аккаунт: {me.first_name} (@{me.username or '?'})")

    print("Загружаю диалоги...")
    dialogs = await client.get_dialogs(limit=None)
    print(f"  закэшировано {len(dialogs)} диалогов\n")

    ok, missing = [], []
    for ch in channels:
        ref = ch.get("id") or ch.get("username")
        name = ch["name"]
        try:
            entity = await client.get_entity(ref)
            ok.append((name, ref, getattr(entity, "title", name)))
        except Exception as e:
            missing.append((name, ref, str(e)[:80]))

    print(f"✅ Доступно: {len(ok)}/{len(channels)}")
    for name, ref, title in ok:
        print(f"   • {name}  ({ref})")

    if missing:
        print(f"\n❌ Недоступно: {len(missing)}")
        for name, ref, err in missing:
            print(f"   • {name}  ({ref}) — {err}")
        print("\nДля исправления: подпишись на эти каналы с аккаунта")
        print(f"@{me.username or me.first_name} и повтори проверку.")

    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
