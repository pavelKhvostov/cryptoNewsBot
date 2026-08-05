"""Одноразовый интерактивный логин Telethon: телефон → код → 2FA.

Запускает владелец вручную: python scripts/create_session.py
Создаёт data/<TG_SESSION>.session для юзер-сессии коллектора.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from telethon.sync import TelegramClient


def main() -> None:
    load_dotenv()
    api_id = os.environ.get("TG_API_ID", "").strip()
    api_hash = os.environ.get("TG_API_HASH", "").strip()
    session = os.environ.get("TG_SESSION", "sentinel").strip() or "sentinel"
    if not api_id.isdigit() or not api_hash:
        sys.exit("Заполни TG_API_ID (число) и TG_API_HASH в .env — взять на my.telegram.org.")

    Path("data").mkdir(exist_ok=True)
    session_path = f"data/{session}"
    with TelegramClient(session_path, int(api_id), api_hash) as client:
        me = client.get_me()
        print(f"Готово: сессия {session_path}.session создана (аккаунт: {me.first_name}).")


if __name__ == "__main__":
    main()
