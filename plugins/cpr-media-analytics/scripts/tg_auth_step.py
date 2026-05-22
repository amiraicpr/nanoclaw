"""Неинтерактивная авторизация Telethon в два шага.

Шаг 1 — запросить код:
    python scripts/tg_auth_step.py request +998901234567

Шаг 2 — ввести код (и пароль 2FA, если есть):
    python scripts/tg_auth_step.py signin +998901234567 12345
    python scripts/tg_auth_step.py signin +998901234567 12345 МойПароль2FA
"""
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

from src.collectors.telegram_collector import make_client


async def request(phone: str):
    client = make_client()
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        print(f"Уже авторизован как: {me.first_name} (@{me.username or '?'})")
        await client.disconnect()
        return
    sent = await client.send_code_request(phone)
    print(f"Код отправлен. phone_code_hash: {sent.phone_code_hash}")
    print("Сохрани этот hash и введи код:")
    print(f"  python scripts/tg_auth_step.py signin {phone} <код> [пароль_2fa]")
    # Сохраняем hash в файл, чтобы не передавать вручную
    (PROJECT_DIR / "data" / ".tg_phone_hash").write_text(sent.phone_code_hash)
    await client.disconnect()


async def signin(phone: str, code: str, password: str | None = None):
    from telethon.errors import SessionPasswordNeededError
    client = make_client()
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        print(f"Уже авторизован как: {me.first_name} (@{me.username or '?'})")
        await client.disconnect()
        return

    hash_file = PROJECT_DIR / "data" / ".tg_phone_hash"
    if not hash_file.exists():
        print("Сначала запусти: python scripts/tg_auth_step.py request <phone>")
        await client.disconnect()
        return
    phone_code_hash = hash_file.read_text().strip()

    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
    except SessionPasswordNeededError:
        if not password:
            print("Включена 2FA. Запусти ещё раз с паролем:")
            print(f"  python scripts/tg_auth_step.py signin {phone} {code} <пароль>")
            await client.disconnect()
            return
        await client.sign_in(password=password)

    me = await client.get_me()
    print(f"Успешно! Авторизован как: {me.first_name} (@{me.username or '?'})")
    print(f"Сессия: data/telegram.session")
    hash_file.unlink(missing_ok=True)
    await client.disconnect()


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "request":
        asyncio.run(request(sys.argv[2]))
    elif cmd == "signin":
        phone = sys.argv[2]
        code = sys.argv[3]
        password = sys.argv[4] if len(sys.argv) > 4 else None
        asyncio.run(signin(phone, code, password))
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
