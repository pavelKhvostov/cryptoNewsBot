"""Печать chat_id всех диалогов юзер-сессии — чтобы вписать приватный канал в config.yaml.

Запуск: python scripts/list_dialogs.py (нужна созданная сессия, см. create_session.py)
"""
from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from telethon.sync import TelegramClient


def main() -> None:
    load_dotenv()
    api_id = os.environ.get("TG_API_ID", "").strip()
    api_hash = os.environ.get("TG_API_HASH", "").strip()
    session = os.environ.get("TG_SESSION", "sentinel").strip() or "sentinel"
    if not api_id.isdigit() or not api_hash:
        sys.exit("Заполни TG_API_ID и TG_API_HASH в .env.")

    with TelegramClient(f"data/{session}", int(api_id), api_hash) as client:
        if not client.is_user_authorized():
            sys.exit("Сессия невалидна. Сначала: python scripts/create_session.py")
        print(f"{'chat_id':>15}  название")
        for dialog in client.iter_dialogs():
            print(f"{dialog.id:>15}  {dialog.title}")


if __name__ == "__main__":
    main()
