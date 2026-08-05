# CryptoNews Sentinel Bot

Telegram-бот: собирает крипто-новости (Telethon-каналы, RSS, CryptoPanic, календарь ForexFactory), дедуплицирует, скорит через LLM (Groq) с фолбэком на ключевые слова, доставляет подписчикам в личку через aiogram.

## Документы — источник истины

- `PROJECT_IDEA.md` — зачем и для кого.
- `SPECIFICATION.md` — ЕДИНСТВЕННЫЙ источник требований: схема БД (§3), модули (§4–10), тесты (§11), Definition of Done (§12). При конфликте кода и спецификации побеждает спецификация. Не выдумывай требования, которых нет в спецификации.

## Стек

Python 3.12, asyncio. Telethon (MTProto-чтение каналов), aiogram 3 (бот), feedparser+httpx (RSS), rapidfuzz (дедуп), groq (LLM), aiosqlite (SQLite). Тесты: pytest + pytest-asyncio. Деплой: Docker.

## Структура

```
src/            # код: collectors/ pipeline/ delivery/ ops/
scripts/        # create_session.py, list_dialogs.py
tests/          # pytest, фикстуры в tests/fixtures/
config.yaml     # источники и настройки (см. SPECIFICATION §2.2)
.env            # секреты — НИКОГДА не коммитить, есть .env.example
data/           # sentinel.db, telethon-сессия — вне git
```

## Команды

```
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
pytest -q                      # тесты, должны быть зелёными перед каждым коммитом
python scripts/create_session.py   # одноразовый логин Telethon (интерактивно, НЕ автоматизировать)
python -m src.main             # запуск бота
docker compose up -d           # прод-запуск
```

## Правила кода

- Один модуль = одна зона ответственности из SPECIFICATION §4–10. Не смешивать.
- Все внешние вызовы (Groq, RSS, Telegram, CryptoPanic) — с timeout, retry и обработкой ошибок по спецификации. Ни один упавший коллектор не роняет процесс.
- Весь пользовательский текст бота — на русском, шаблоны в `src/delivery/templates.py`.
- Времена: в БД UTC ISO-8601, пользователю — МСК. Никаких naive datetime.
- Типизация обязательна (mypy-совместимая), dataclasses для моделей.
- Без TODO/заглушек в коммитах. Фича либо реализована по спеке, либо не начата.
- Секреты только через env. В логи не попадают токены и содержимое приватных каналов.
- Тесты без сети: все внешние API мокаются.

## Фазы

Собираем по фазам из SPECIFICATION §12: Ф1 (MVP) → Ф2 (LLM) → Ф3 (макро) → Ф4 (ops). Не начинать следующую фазу, пока DoD текущей не выполнен и pytest не зелёный.

## Субагенты

- `architect` — декомпозиция фазы, интерфейсы между модулями.
- `python-engineer` — реализация модулей по спеке.
- `integrations-engineer` — Telethon/Groq/RSS/FF-адаптеры.
- `qa-reviewer` — только читает и запускает тесты, НИКОГДА не редактирует.

Если доступен Context7 MCP — сверяй актуальные API Telethon/aiogram/groq через него, не полагайся на память.
