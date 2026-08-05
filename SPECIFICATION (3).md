# SPECIFICATION — CryptoNews Sentinel Bot

> Слой 2 методологии Spec-First. Детальный чертёж для автономной сборки Claude Code. Без TODO-заглушек. Реализация не должна требовать уточнений.

## 1. Обзор и границы

Один Python-процесс, внутри — asyncio-таски: коллекторы → пайплайн → доставка. Хранилище — один файл SQLite. Внешние зависимости: Telegram (MTProto + Bot API), RSS-фиды, Groq API (Фаза 2), CryptoPanic API и ForexFactory XML (Фаза 3).

**MVP-scope (Фаза 1)**: модули M1, M2, M3, M6 (только точный хэш), M7 (только keywords), M8 (команды /start /stop /status /threshold /help). Остальное — последующие фазы, но схема БД создаётся полной с первого дня.

Часовой пояс всех отображаемых времён: **Europe/Moscow (МСК)**. В БД всё хранится в UTC ISO-8601.

## 2. Конфигурация

### 2.1 .env (секреты; в git не попадает, есть .env.example с плейсхолдерами)

```
BOT_TOKEN=            # токен от @BotFather
TG_API_ID=            # с my.telegram.org
TG_API_HASH=          # с my.telegram.org
TG_SESSION=sentinel   # имя файла Telethon-сессии
GROQ_API_KEY=         # console.groq.com, нужен с Фазы 2
CRYPTOPANIC_TOKEN=    # cryptopanic.com/developers, нужен с Фазы 3
OWNER_CHAT_ID=        # числовой chat_id владельца — для алертов
```

### 2.2 config.yaml (не секреты; в git попадает)

```yaml
telegram_channels:            # источники Telethon
  - id: "@Mr_Trader_Pro"      # публичный: юзернейм
    title: "Mr Trader Pro"
    trust: opinion            # opinion | news
  - id: -1001234567890        # приватный: числовой chat_id (получить scripts/list_dialogs.py)
    title: "С 0 до Сатоши"
    trust: opinion
    private: true             # факты пересказывать, текст не ретранслировать
rss_feeds:
  - url: "https://www.coindesk.com/arc/outboundfeeds/rss/"
    title: CoinDesk
  - url: "https://cointelegraph.com/rss"
    title: Cointelegraph
  - url: "https://www.theblock.co/rss.xml"
    title: The Block
  - url: "https://decrypt.co/feed"
    title: Decrypt
intervals:
  rss_seconds: 90
  cryptopanic_seconds: 300
  ff_calendar_seconds: 600
  ff_calendar_hot_seconds: 120      # в окне ±30 мин от high-impact события
scoring:
  min_impact_default: 6
  urgent_impact: 9                  # 🚨 и мгновенная доставка
  max_posts_per_hour: 6             # антифлуд на подписчика (кроме 🚨)
dedup:
  fuzzy_threshold: 85               # rapidfuzz token_set_ratio
  window_hours: 24
llm:
  provider: groq
  model: "llama-3.3-70b-versatile"
  temperature: 0.2
  max_retries: 3
  timeout_seconds: 20
```

Валидация конфига при старте: отсутствие BOT_TOKEN / TG_API_ID / TG_API_HASH — фатальная ошибка с понятным сообщением; отсутствие GROQ_API_KEY — предупреждение и режим keywords-only.

## 3. Схема БД (SQLite, файл data/sentinel.db)

Все таймстампы — TEXT ISO-8601 UTC (`2026-08-05T14:30:00Z`). JSON — TEXT с сериализованным JSON. Включить `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;`. Миграции: таблица `schema_version(version INTEGER)`, миграции применяются последовательно при старте.

```sql
CREATE TABLE sources (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  type        TEXT NOT NULL CHECK (type IN ('telegram','rss','cryptopanic','ff_calendar')),
  identifier  TEXT NOT NULL,            -- @username | chat_id | url фида | 'cryptopanic' | 'ff'
  title       TEXT NOT NULL,
  trust       TEXT NOT NULL DEFAULT 'news' CHECK (trust IN ('news','opinion')),
  is_private  INTEGER NOT NULL DEFAULT 0,
  enabled     INTEGER NOT NULL DEFAULT 1,
  added_at    TEXT NOT NULL,
  UNIQUE(type, identifier)
);

CREATE TABLE news_items (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id     INTEGER NOT NULL REFERENCES sources(id),
  external_id   TEXT,                   -- message_id | rss guid | cryptopanic id
  url           TEXT,
  title         TEXT NOT NULL,          -- для TG-постов: первые 200 символов текста
  content       TEXT NOT NULL DEFAULT '',
  published_at  TEXT NOT NULL,
  collected_at  TEXT NOT NULL,
  content_hash  TEXT NOT NULL,          -- sha256(normalized_title)
  duplicate_of  INTEGER REFERENCES news_items(id),  -- NULL = оригинал
  status        TEXT NOT NULL DEFAULT 'new'
                CHECK (status IN ('new','duplicate','scored','filtered_out','delivered','error')),
  raw_json      TEXT NOT NULL DEFAULT '{}',
  UNIQUE(source_id, external_id)
);
CREATE INDEX idx_news_hash ON news_items(content_hash);
CREATE INDEX idx_news_status ON news_items(status);
CREATE INDEX idx_news_collected ON news_items(collected_at);

CREATE TABLE scores (
  news_item_id  INTEGER PRIMARY KEY REFERENCES news_items(id),
  impact        INTEGER NOT NULL CHECK (impact BETWEEN 0 AND 10),
  category      TEXT NOT NULL CHECK (category IN
                ('macro','regulation','hack','whale','listing','etf_institutional','market','other')),
  sentiment     TEXT NOT NULL CHECK (sentiment IN ('bullish','bearish','neutral')),
  coins         TEXT NOT NULL DEFAULT '[]',   -- JSON-массив тикеров: ["BTC","ETH"]
  summary_ru    TEXT NOT NULL,
  scored_by     TEXT NOT NULL CHECK (scored_by IN ('llm','keywords')),
  scored_at     TEXT NOT NULL
);

CREATE TABLE subscribers (
  chat_id           INTEGER PRIMARY KEY,
  username          TEXT,
  first_name        TEXT,
  is_active         INTEGER NOT NULL DEFAULT 1,
  is_owner          INTEGER NOT NULL DEFAULT 0,
  min_impact        INTEGER NOT NULL DEFAULT 6 CHECK (min_impact BETWEEN 1 AND 10),
  muted_categories  TEXT NOT NULL DEFAULT '[]',   -- JSON-массив категорий
  quiet_hours       TEXT,                          -- "23-08" по МСК или NULL
  plan              TEXT NOT NULL DEFAULT 'free',  -- зарезервировано под v2, логики нет
  joined_at         TEXT NOT NULL
);

CREATE TABLE deliveries (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  news_item_id  INTEGER NOT NULL REFERENCES news_items(id),
  chat_id       INTEGER NOT NULL REFERENCES subscribers(chat_id),
  delivered_at  TEXT NOT NULL,
  tg_message_id INTEGER,
  UNIQUE(news_item_id, chat_id)
);

CREATE TABLE calendar_events (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  external_key TEXT NOT NULL UNIQUE,   -- title+country+event_time
  title        TEXT NOT NULL,
  country      TEXT NOT NULL,          -- "USD","EUR","CNY",...
  impact       TEXT NOT NULL CHECK (impact IN ('high','medium','low')),
  event_time   TEXT NOT NULL,          -- UTC
  forecast     TEXT,
  previous     TEXT,
  actual       TEXT,
  announced_60 INTEGER NOT NULL DEFAULT 0,
  announced_5  INTEGER NOT NULL DEFAULT 0,
  result_sent  INTEGER NOT NULL DEFAULT 0
);
```

RLS-политики: неприменимо (SQLite, однопользовательский процесс). Эквивалент безопасности: файл БД вне git, права 600, никакого сетевого доступа к БД.

## 4. Модуль M1 — Storage & Config (src/config.py, src/db.py, src/models.py)

**User story**: как процесс, я при старте получаю валидную типизированную конфигурацию и готовую схему БД, чтобы любой модуль работал через DAO без сырого SQL в бизнес-коде.

**Интерфейс:**

```python
@dataclass
class RawItem:            # результат коллектора до нормализации
    source_type: str      # 'telegram' | 'rss' | 'cryptopanic'
    source_identifier: str
    external_id: str | None
    url: str | None
    title: str
    content: str
    published_at: datetime  # aware UTC

class Config:             # собран из env + config.yaml, immutable
    @classmethod
    def load(cls, env_path: str = ".env", yaml_path: str = "config.yaml") -> "Config": ...

class Database:
    async def connect(self, path: str) -> None      # + миграции
    async def upsert_source(...) -> int
    async def insert_news_item(item: NewsItem) -> int | None   # None при UNIQUE-конфликте
    async def find_by_hash(hash: str, window_hours: int) -> list[NewsItem]
    async def recent_titles(window_hours: int) -> list[tuple[int, str]]
    async def save_score(score: Score) -> None
    async def get_active_subscribers() -> list[Subscriber]
    async def upsert_subscriber(...) -> None
    async def record_delivery(...) -> None
    async def deliveries_last_hour(chat_id: int) -> int
```

**Edge cases**: повреждённый config.yaml → фатальная ошибка со строкой и позицией; БД заблокирована другим процессом → retry 3× по 1с, затем фатально; отсутствует папка data/ → создать.

## 5. Модуль M2 — Telegram-коллектор (src/collectors/tg_listener.py)

**User story**: как трейдер, я получаю посты из отслеживаемых каналов в пайплайне не позднее 5 секунд после публикации.

**Логика**: Telethon-клиент на юзер-сессии (файл сессии создаётся заранее `scripts/create_session.py`, интерактивно: телефон → код → 2FA). Подписка `client.on(events.NewMessage(chats=[...]))` на список из config.telegram_channels. Каждое сообщение → RawItem → ingest_queue.

**Правила извлечения**: `title` = первые 200 символов текста без переносов; `content` = полный текст; посты без текста (только медиа) — пропускать; альбомы (grouped_id) — брать только первое сообщение группы; `url` = t.me-ссылка для публичных каналов, NULL для приватных; отредактированные сообщения (events.MessageEdited) — игнорировать.

**Приватные каналы** (`private: true` в конфиге): в пайплайн уходит полный текст (для скоринга), но флаг `is_private` источника запрещает sender'у цитировать content — только summary_ru своими словами (см. M8).

**Edge cases**: FloodWaitError → `asyncio.sleep(e.seconds + 5)`, лог warning; отключение сети → Telethon reconnect автоматически, при >120с разрыва — лог error и алерт владельцу (Фаза 4); канал недоступен при старте (kicked/не подписан) → лог error по каналу, остальные работают; сессия невалидна → фатальная ошибка с инструкцией перезапустить create_session.py.

## 6. Модуль M3 — RSS-коллектор + M6 Дедупликация + M7 Скоринг

### 6.1 RSS-поллер (src/collectors/rss_poller.py)

Каждые `rss_seconds`: для каждого фида GET с заголовками `If-None-Match`/`If-Modified-Since` (кэш etag в памяти), timeout 10с, User-Agent `SentinelBot/1.0`. 304 → пропустить. Parse через feedparser: entry → RawItem (`external_id` = entry.id или link; `published_at` = published_parsed, при отсутствии — now; `content` = summary, очищенный от HTML-тегов). Новизна элемента гарантируется UNIQUE(source_id, external_id) — дубль вставки просто отбрасывается.

**Edge cases**: фид недоступен/5xx/timeout → лог warning, пропуск итерации, счётчик consecutive_failures; ≥10 подряд → алерт владельцу (Фаза 4); битый XML → feedparser.bozo → обработать то, что распарсилось; время публикации в будущем → заменить на now.

### 6.2 Дедупликация (src/pipeline/dedup.py)

Вход — новый news_item. Шаг 1 (Фаза 1): `content_hash` = sha256 от normalized_title (lowercase, удалены пунктуация/эмодзи/двойные пробелы, NFC-нормализация). Совпадение хэша в окне 24ч → `status='duplicate'`, `duplicate_of=id` оригинала, стоп. Шаг 2 (Фаза 2): `rapidfuzz.fuzz.token_set_ratio(normalized_title, каждый заголовок из recent_titles(24))` ≥ 85 → дубликат. Оптимизация: сравнивать только при совпадении хотя бы одного «якорного» токена (тикер/имя собственное длиной ≥4). Дубликаты не скорятся и не доставляются.

### 6.3 Скоринг (src/pipeline/scorer.py)

**Фаза 1 — keywords**: словарь `KEYWORD_RULES: list[tuple[pattern, impact, category]]` в config-модуле, регистронезависимые regex по RU и EN. Минимальный обязательный набор:

| Паттерн (regex, i) | impact | category |
|---|---|---|
| `hack\|exploit\|взлом\|эксплойт\|drained` | 9 | hack |
| `SEC\|CFTC\|ЦБ РФ\|запрет\|ban(ned)?\|регулят` | 7 | regulation |
| `ETF\|BlackRock\|Fidelity\|институционал` | 7 | etf_institutional |
| `ФРС\|Fed\|Powell\|CPI\|инфляц\|ставк\|rate (cut\|hike)\|NFP\|FOMC` | 8 | macro |
| `listing\|листинг\|delist` | 6 | listing |
| `liquidat\|ликвидац\|whale\|кит(ы\|ов)?\b\|перев[её]л` | 6 | whale |
| `bankrupt\|банкрот\|insolven\|halt(ed)? withdraw` | 9 | market |
| `partnership\|партн[её]рств\|integrat` | 4 | market |

Совпало несколько — берётся максимальный impact и его категория. Ничего не совпало → impact 2, category other. `sentiment='neutral'`, `summary_ru` = title (усечённый до 250), `scored_by='keywords'`.

**Фаза 2 — LLM (Groq)**: запрос chat.completions, model/temperature из конфига, `response_format={"type":"json_object"}`. Системный промпт (дословно):

```
Ты — аналитик крипторынка. Оцени новость и верни СТРОГО JSON без пояснений:
{"impact": <0-10>, "category": "<macro|regulation|hack|whale|listing|etf_institutional|market|other>",
 "sentiment": "<bullish|bearish|neutral>", "coins": ["<тикеры>"], "summary_ru": "<1-2 предложения по-русски>"}
Шкала impact: 0-3 шум/реклама/мнение без фактов; 4-5 заметно для отдельных монет;
6-7 значимо для рынка (регуляция, листинги, крупные партнёрства);
8 макро-данные и решения ФРС; 9-10 срочное: взломы, банкротства, запреты, форс-мажор.
Рекламные и реферальные посты, розыгрыши, «сигналы» без новости — всегда impact 0-2.
summary_ru — факты, без воды, без эмодзи.
```

User-сообщение: `Источник: {title источника} ({trust})\nЗаголовок: {title}\nТекст: {content[:1500]}`.

Валидация ответа: json.loads → проверка типов и допустимых значений; невалидно → ретрай (до max_retries, паузы 1с/2с/4с); все ретраи неудачны или HTTP 429/5xx после ретраев → keyword-фолбэк, лог warning. Rate limit: собственный семафор — не более 25 запросов/мин. `trust=opinion` источники: impact капится на 7 (сигнальные каналы не могут генерить 🚨).

## 7. Модуль M4 — CryptoPanic (Фаза 3, src/collectors/cryptopanic.py)

GET `https://cryptopanic.com/api/developer/v2/posts/?auth_token={TOKEN}&public=true` каждые `cryptopanic_seconds`. Маппинг: post.title → title; post.url → url; post.id → external_id; post.published_at → published_at; content = ''. Ответ не-200 или не-JSON → лог warning, пропуск итерации; 429 → удвоить интервал до конца часа. Дедуп отсечёт пересечения с RSS/TG.

## 8. Модуль M5 — Календарь ForexFactory (Фаза 3, src/collectors/ff_calendar.py)

GET `https://nfs.faireconomy.media/ff_calendar_thisweek.xml` каждые `ff_calendar_seconds`. Парсинг XML: event → upsert в calendar_events по external_key. Отбираются только `impact='high'` и country ∈ {USD, EUR, CNY}. Планировщик-таск раз в 30с проверяет:

- `event_time - now ∈ (55, 65] мин` и `announced_60=0` → сообщение-анонс, `announced_60=1`.
- `event_time - now ∈ (0, 5] мин` и `announced_5=0` → сообщение «через 5 минут», `announced_5=1`.
- `now > event_time` и `result_sent=0`: перейти в hot-режим поллинга (интервал `ff_calendar_hot_seconds`); при появлении `actual` → сообщение «факт vs прогноз» (+ вычисление «выше/ниже/в рамках прогноза» числовым сравнением, если оба значения парсятся как числа), `result_sent=1`. Если actual не появился за 90 мин — result_sent=1 без сообщения, лог warning.

Календарные сообщения идут напрямую в sender с фиксированным impact 8 (анонсы — 7), category macro, минуя LLM.

## 9. Модуль M8 — Доставка (src/delivery/)

### 9.1 Команды бота (aiogram 3, все ответы на русском)

| Команда | Поведение | Ответ (шаблон) |
|---|---|---|
| /start | upsert подписчика, is_active=1; если chat_id==OWNER_CHAT_ID → is_owner=1 | Приветствие + краткая справка + текущие настройки |
| /stop | is_active=0 | «Рассылка остановлена. /start — включить обратно.» |
| /status | статистика | «За 24ч: собрано N, уникальных M, доставлено тебе K. Порог: X. Категории: все/список. Аптайм: T.» |
| /threshold N | валидация 1–10, иначе подсказка | «Порог важности: N. Будут приходить новости с impact ≥ N.» |
| /categories | инлайн-клавиатура: 8 категорий, toggle mute | Обновление сообщения с ✅/🔇 по каждой категории |
| /quiet HH-HH | «23-08», валидация; /quiet off — сброс | «Тихие часы: 23:00–08:00 МСК. Срочные 🚨 приходят всегда.» |
| /help | список команд | Список с примерами |
| неизвестное | подсказка | «Не понял. /help — список команд.» |

Команды владельца (is_owner=1): /sources — список источников с enabled-статусом и счётчиками за 24ч; /mute_source id и /unmute_source id — toggle enabled.

### 9.2 Sender (src/delivery/sender.py)

Цикл: раз в 10с забирает news_items со status='scored'. Для каждого подписчика (is_active=1) проверки по порядку: impact ≥ min_impact; category ∉ muted_categories; тихие часы (по МСК; пропуск, если impact < urgent_impact); антифлуд — deliveries_last_hour < max_posts_per_hour ИЛИ impact ≥ urgent_impact. Прошёл — отправка, запись в deliveries, status='delivered' (после первой успешной доставки хотя бы одному).

Не прошедшие никому за 6 часов → status='filtered_out'.

**Формат сообщения (HTML parse_mode):**

```
{🚨 если impact≥9}{эмодзи категории} <b>{summary_ru}</b>

{▲ bullish | ▼ bearish | ◆ neutral} · impact {N}/10 · {тикеры через ", "}
{время published_at в МСК, HH:MM} · <a href="{url}">{название источника}</a>
```

Эмодзи категорий: macro 🏦, regulation ⚖️, hack 🔓, whale 🐋, listing 📥, etf_institutional 🏛️, market 📊, other 📰. Для источников is_private=1: строка источника без ссылки — «по данным закрытого канала». Telegram RetryAfter → sleep retry_after+1 и повтор; Forbidden (юзер заблокировал бота) → is_active=0, лог info; сообщение >4096 символов → усечь content, summary_ru не трогать.

## 10. Модуль M9 — Ops (Фаза 4)

Логи: stdlib logging, формат `%(asctime)s %(levelname)s %(name)s %(message)s`, уровень из env LOG_LEVEL (default INFO), ротация RotatingFileHandler 10МБ×5 + stdout. Health-таск раз в 60с: если у коллектора нет успешной итерации/события >10 мин — однократный алерт владельцу в личку (повтор не чаще раза в час на коллектор). Docker: python:3.12-slim, non-root user, volume ./data:/app/data, restart: always. Graceful shutdown по SIGTERM: закрыть Telethon, дописать очередь, закрыть БД.

## 11. Тесты (pytest, обязательные)

- Дедуп: одинаковые заголовки с разной пунктуацией → duplicate; похожие ≥85 → duplicate; разные → оба оригиналы.
- Keyword-скоринг: по одному кейсу на каждую строку таблицы §6.3 + кейс «ничего не совпало».
- Валидация LLM-ответа: валидный JSON, битый JSON, JSON с недопустимой категорией → фолбэк.
- Sender-фильтры: порог, mute категории, тихие часы (🚨 проходит), антифлуд (🚨 проходит).
- Парсер FF XML: фикстура-файл → корректный upsert; событие с текстовым forecast («0.2%») → числовое сравнение работает.
- Нормализация RSS: entry без published → now; HTML в summary вычищен.

Все тесты без сети: внешние вызовы мокаются. Фикстуры — в tests/fixtures/.

## 12. Definition of Done по фазам

- **Ф1**: `docker compose up` поднимает бота; посты из 2 настроенных TG-каналов и 4 RSS-фидов доходят до владельца согласно keyword-порогу; команды §9.1 (кроме /categories, /quiet) работают; pytest зелёный.
- **Ф2**: ≥95% новостей получают LLM-скор с первого запроса; обрыв Groq не роняет пайплайн (проверяется тестом с моком 500-ки); нечёткий дедуп включён.
- **Ф3**: календарные анонсы и факты приходят по логике §8; CryptoPanic-поток включён; /categories и /quiet работают.
- **Ф4**: убийство процесса → автоперезапуск и алерт; молчание фида 10 мин → алерт; логи ротируются.
