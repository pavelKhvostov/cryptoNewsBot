# CryptoNews Sentinel Bot

Telegram-бот: собирает крипто-новости (Telethon-каналы + RSS), дедуплицирует, скорит и присылает подписчикам в личку только рыночно значимое. Документация: `PROJECT_IDEA.md` (зачем), `SPECIFICATION.md` (единственный источник требований), `CLAUDE.md` (правила проекта).

**Статус: Фаза 2** — RSS (+опционально Telethon) коллекторы, дедуп (точный + нечёткий rapidfuzz), LLM-скоринг Groq с русским саммари и подробным пересказом (фолбэк — keywords), картинки статей через превью ссылок, команды /start /stop /status /threshold /help. Фазы 3–4 (макро-календарь, CryptoPanic, ops) — впереди.

Для LLM-аналитики нужен `GROQ_API_KEY` (console.groq.com, бесплатно); без него бот работает в keyword-режиме с английскими заголовками.

## Первый запуск

1. **Зависимости**:
   ```bash
   python3.12 -m venv .venv && . .venv/bin/activate
   pip install -r requirements.txt
   ```
2. **Секреты**: `cp .env.example .env` и заполни:
   - `BOT_TOKEN` — у @BotFather (`/newbot` или Revoke старого токена) — обязателен;
   - `OWNER_CHAT_ID` — свой числовой chat_id (спроси у @userinfobot);
   - `TG_API_ID`, `TG_API_HASH` — на my.telegram.org → API development tools. **Опционально**: если оставить пустыми, бот работает только на RSS-фидах, без Telegram-каналов (шаги 3–4 тогда пропусти).
3. **Telethon-сессия** (одноразово, интерактивно — телефон → код → 2FA; только если заполнены TG_API_ID/TG_API_HASH):
   ```bash
   python scripts/create_session.py
   ```
4. **Приватные каналы**: `python scripts/list_dialogs.py` — найди числовой chat_id и впиши в `config.yaml` вместо плейсхолдера `-1001234567890`.
5. **Запуск**:
   ```bash
   python -m src.main          # локально
   docker compose up -d        # прод (restart: always)
   ```
6. Напиши боту `/start`.

## Проверка

```bash
pytest -q        # тесты должны быть зелёными
```

Данные (SQLite + сессия) живут в `data/` — в git не попадают, как и `.env`.
