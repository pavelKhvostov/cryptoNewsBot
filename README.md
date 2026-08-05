# CryptoNews Sentinel Bot

Telegram-бот: собирает крипто-новости (Telethon-каналы + RSS), дедуплицирует, скорит и присылает подписчикам в личку только рыночно значимое. Документация: `PROJECT_IDEA.md` (зачем), `SPECIFICATION.md` (единственный источник требований), `CLAUDE.md` (правила проекта).

**Статус: все 4 фазы готовы.** Коллекторы RSS (+опционально Telethon), макро-календарь ForexFactory (анонсы high-impact USD/EUR/CNY событий за 60 и 5 минут), дедуп (точный + нечёткий rapidfuzz), LLM-скоринг Groq с русским саммари и подробным пересказом (фолбэк — keywords), картинки статей через превью ссылок, команды /start /stop /status /threshold /categories /quiet /help + владельцу /sources /mute_source /unmute_source. Ops: health-алерты владельцу при молчании коллектора >10 мин, алерт при рестарте, лог-ротация data/sentinel.log (10 МБ × 5), graceful shutdown, Docker restart: always.

Для LLM-аналитики нужен `GROQ_API_KEY` (console.groq.com, бесплатно); без него бот работает в keyword-режиме с английскими заголовками. Коллектор CryptoPanic написан, но выключен: их API стал платным (от $50/нед) — включится сам, если вписать `CRYPTOPANIC_TOKEN`. Поле actual в XML ForexFactory не отдаётся — «факт vs прогноз» сработает, только если фид начнёт его публиковать; анонсы работают всегда.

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
