"""M1 — хранилище: схема БД, миграции, DAO. Весь SQL живёт только здесь."""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite

from src.models import (
    CalendarEvent,
    DeliveryCandidate,
    NewsItem,
    Score,
    Subscriber,
    iso_utc,
    utc_now_iso,
)

log = logging.getLogger(__name__)

_CONNECT_RETRIES = 3
_CONNECT_RETRY_DELAY = 1.0

# SPECIFICATION §3 — схема создаётся полной с первого дня
_SCHEMA_V1 = """
CREATE TABLE sources (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  type        TEXT NOT NULL CHECK (type IN ('telegram','rss','cryptopanic','ff_calendar')),
  identifier  TEXT NOT NULL,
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
  external_id   TEXT,
  url           TEXT,
  title         TEXT NOT NULL,
  content       TEXT NOT NULL DEFAULT '',
  published_at  TEXT NOT NULL,
  collected_at  TEXT NOT NULL,
  content_hash  TEXT NOT NULL,
  duplicate_of  INTEGER REFERENCES news_items(id),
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
  coins         TEXT NOT NULL DEFAULT '[]',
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
  muted_categories  TEXT NOT NULL DEFAULT '[]',
  quiet_hours       TEXT,
  plan              TEXT NOT NULL DEFAULT 'free',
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
  external_key TEXT NOT NULL UNIQUE,
  title        TEXT NOT NULL,
  country      TEXT NOT NULL,
  impact       TEXT NOT NULL CHECK (impact IN ('high','medium','low')),
  event_time   TEXT NOT NULL,
  forecast     TEXT,
  previous     TEXT,
  actual       TEXT,
  announced_60 INTEGER NOT NULL DEFAULT 0,
  announced_5  INTEGER NOT NULL DEFAULT 0,
  result_sent  INTEGER NOT NULL DEFAULT 0
);
"""

_SCHEMA_V2 = """
ALTER TABLE scores ADD COLUMN detail_ru TEXT NOT NULL DEFAULT '';
"""

_SCHEMA_V3 = """
ALTER TABLE scores ADD COLUMN market_ru TEXT NOT NULL DEFAULT '';
"""

_SCHEMA_V4 = """
CREATE TABLE service_state (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

_MIGRATIONS: list[str] = [_SCHEMA_V1, _SCHEMA_V2, _SCHEMA_V3, _SCHEMA_V4]


def _cutoff_iso(window_hours: int) -> str:
    return iso_utc(datetime.now(timezone.utc) - timedelta(hours=window_hours))


def _row_to_news_item(row: aiosqlite.Row) -> NewsItem:
    return NewsItem(
        id=row["id"],
        source_id=row["source_id"],
        external_id=row["external_id"],
        url=row["url"],
        title=row["title"],
        content=row["content"],
        published_at=row["published_at"],
        collected_at=row["collected_at"],
        content_hash=row["content_hash"],
        duplicate_of=row["duplicate_of"],
        status=row["status"],
        raw_json=row["raw_json"],
    )


def _row_to_candidate(row: aiosqlite.Row) -> DeliveryCandidate:
    score = Score(
        news_item_id=row["id"],
        impact=row["impact"],
        category=row["category"],
        sentiment=row["sentiment"],
        coins=json.loads(row["coins"]),
        summary_ru=row["summary_ru"],
        detail_ru=row["detail_ru"],
        market_ru=row["market_ru"],
        scored_by=row["scored_by"],
        scored_at=row["scored_at"],
    )
    return DeliveryCandidate(
        item=_row_to_news_item(row),
        score=score,
        source_title=row["source_title"],
        source_is_private=bool(row["source_is_private"]),
    )


def _row_to_calendar_event(row: aiosqlite.Row) -> CalendarEvent:
    return CalendarEvent(
        id=row["id"],
        external_key=row["external_key"],
        title=row["title"],
        country=row["country"],
        impact=row["impact"],
        event_time=row["event_time"],
        forecast=row["forecast"],
        previous=row["previous"],
        actual=row["actual"],
        announced_60=bool(row["announced_60"]),
        announced_5=bool(row["announced_5"]),
        result_sent=bool(row["result_sent"]),
    )


def _row_to_subscriber(row: aiosqlite.Row) -> Subscriber:
    return Subscriber(
        chat_id=row["chat_id"],
        username=row["username"],
        first_name=row["first_name"],
        is_active=bool(row["is_active"]),
        is_owner=bool(row["is_owner"]),
        min_impact=row["min_impact"],
        muted_categories=json.loads(row["muted_categories"]),
        quiet_hours=row["quiet_hours"],
        plan=row["plan"],
        joined_at=row["joined_at"],
    )


class Database:
    def __init__(self) -> None:
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() не вызван")
        return self._conn

    async def connect(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        last_error: Exception | None = None
        for attempt in range(_CONNECT_RETRIES + 1):
            try:
                conn = await aiosqlite.connect(path)
                conn.row_factory = aiosqlite.Row
                await conn.execute("PRAGMA journal_mode=WAL")
                await conn.execute("PRAGMA foreign_keys=ON")
                self._conn = conn
                await self._migrate()
                return
            except sqlite3.OperationalError as exc:
                last_error = exc
                self._conn = None
                if attempt < _CONNECT_RETRIES:
                    log.warning("БД недоступна (%s), повтор через %.0fс", exc, _CONNECT_RETRY_DELAY)
                    await asyncio.sleep(_CONNECT_RETRY_DELAY)
        raise RuntimeError(f"Не удалось открыть БД {path}: {last_error}")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _migrate(self) -> None:
        await self.conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        cursor = await self.conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version")
        row = await cursor.fetchone()
        current = int(row[0])
        for version in range(current + 1, len(_MIGRATIONS) + 1):
            await self.conn.executescript(_MIGRATIONS[version - 1])
            await self.conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
            await self.conn.commit()
            log.info("Применена миграция БД v%d", version)

    # --- sources ---

    async def upsert_source(
        self,
        type_: str,
        identifier: str,
        title: str,
        trust: str = "news",
        is_private: bool = False,
        enabled: bool = True,
    ) -> int:
        await self.conn.execute(
            """
            INSERT INTO sources (type, identifier, title, trust, is_private, enabled, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(type, identifier) DO UPDATE
            SET title = excluded.title, trust = excluded.trust, is_private = excluded.is_private
            """,
            (type_, identifier, title, trust, int(is_private), int(enabled), utc_now_iso()),
        )
        await self.conn.commit()
        cursor = await self.conn.execute(
            "SELECT id FROM sources WHERE type = ? AND identifier = ?", (type_, identifier)
        )
        row = await cursor.fetchone()
        return int(row["id"])

    # --- news_items ---

    async def insert_news_item(self, item: NewsItem) -> int | None:
        """Вставка нового элемента; None при конфликте UNIQUE(source_id, external_id)."""
        try:
            cursor = await self.conn.execute(
                """
                INSERT INTO news_items
                  (source_id, external_id, url, title, content, published_at,
                   collected_at, content_hash, duplicate_of, status, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.source_id,
                    item.external_id,
                    item.url,
                    item.title,
                    item.content,
                    item.published_at,
                    item.collected_at,
                    item.content_hash,
                    item.duplicate_of,
                    item.status,
                    item.raw_json,
                ),
            )
            await self.conn.commit()
            return cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc):
                return None
            raise

    async def get_news_item(self, item_id: int) -> NewsItem | None:
        cursor = await self.conn.execute("SELECT * FROM news_items WHERE id = ?", (item_id,))
        row = await cursor.fetchone()
        return _row_to_news_item(row) if row else None

    async def find_by_hash(self, content_hash: str, window_hours: int) -> list[NewsItem]:
        cursor = await self.conn.execute(
            "SELECT * FROM news_items WHERE content_hash = ? AND collected_at >= ? ORDER BY id",
            (content_hash, _cutoff_iso(window_hours)),
        )
        rows = await cursor.fetchall()
        return [_row_to_news_item(row) for row in rows]

    async def recent_titles(self, window_hours: int) -> list[tuple[int, str]]:
        cursor = await self.conn.execute(
            """
            SELECT id, title FROM news_items
            WHERE duplicate_of IS NULL AND collected_at >= ?
            ORDER BY id
            """,
            (_cutoff_iso(window_hours),),
        )
        rows = await cursor.fetchall()
        return [(row["id"], row["title"]) for row in rows]

    async def mark_duplicate(self, item_id: int, original_id: int) -> None:
        await self.conn.execute(
            "UPDATE news_items SET status = 'duplicate', duplicate_of = ? WHERE id = ?",
            (original_id, item_id),
        )
        await self.conn.commit()

    async def set_status(self, item_id: int, status: str) -> None:
        await self.conn.execute("UPDATE news_items SET status = ? WHERE id = ?", (status, item_id))
        await self.conn.commit()

    async def filter_out_stale(self, hours: int) -> None:
        """Скоренные, но никому не доставленные за N часов → filtered_out."""
        await self.conn.execute(
            "UPDATE news_items SET status = 'filtered_out' WHERE status = 'scored' AND collected_at < ?",
            (_cutoff_iso(hours),),
        )
        await self.conn.commit()

    # --- scores ---

    async def save_score(self, score: Score) -> None:
        """Сохранить скор и перевести элемент в status='scored'."""
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO scores
              (news_item_id, impact, category, sentiment, coins, summary_ru, detail_ru, market_ru,
               scored_by, scored_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                score.news_item_id,
                score.impact,
                score.category,
                score.sentiment,
                json.dumps(score.coins, ensure_ascii=False),
                score.summary_ru,
                score.detail_ru,
                score.market_ru,
                score.scored_by,
                score.scored_at,
            ),
        )
        # доставленные/отфильтрованные не возвращаем в очередь при пере-оценке
        await self.conn.execute(
            "UPDATE news_items SET status = 'scored' WHERE id = ? AND status IN ('new', 'scored', 'error')",
            (score.news_item_id,),
        )
        await self.conn.commit()

    async def get_scored_items(self) -> list[DeliveryCandidate]:
        cursor = await self.conn.execute(
            """
            SELECT n.*, s.impact, s.category, s.sentiment, s.coins, s.summary_ru, s.detail_ru, s.market_ru,
                   s.scored_by, s.scored_at, src.title AS source_title, src.is_private AS source_is_private
            FROM news_items n
            JOIN scores s ON s.news_item_id = n.id
            JOIN sources src ON src.id = n.source_id
            WHERE n.status = 'scored'
            ORDER BY n.id
            """
        )
        rows = await cursor.fetchall()
        return [_row_to_candidate(row) for row in rows]

    async def keyword_scored_recent(
        self, window_hours: int = 24, limit: int = 10
    ) -> list[tuple[NewsItem, str, str]]:
        """(item, title источника, trust) keyword-оценённых оригиналов за окно — для пере-оценки LLM.

        Недоставленные первыми (успеть до отправки), затем по важности.
        """
        cursor = await self.conn.execute(
            """
            SELECT n.*, src.title AS source_title, src.trust AS source_trust
            FROM news_items n
            JOIN scores s ON s.news_item_id = n.id
            JOIN sources src ON src.id = n.source_id
            WHERE s.scored_by = 'keywords' AND n.duplicate_of IS NULL
              AND n.status != 'duplicate' AND n.collected_at >= ?
            ORDER BY CASE WHEN n.status = 'scored' THEN 0 ELSE 1 END, s.impact DESC, n.id DESC
            LIMIT ?
            """,
            (_cutoff_iso(window_hours), limit),
        )
        rows = await cursor.fetchall()
        return [(_row_to_news_item(row), row["source_title"], row["source_trust"]) for row in rows]

    async def digest_24h(self, limit: int = 100, window_hours: int = 24) -> list[DeliveryCandidate]:
        """Оригиналы за окно со скорами, самые важные и свежие сверху — для дайджестов."""
        cursor = await self.conn.execute(
            """
            SELECT n.*, s.impact, s.category, s.sentiment, s.coins, s.summary_ru, s.detail_ru, s.market_ru,
                   s.scored_by, s.scored_at, src.title AS source_title, src.is_private AS source_is_private
            FROM news_items n
            JOIN scores s ON s.news_item_id = n.id
            JOIN sources src ON src.id = n.source_id
            WHERE n.collected_at >= ? AND n.duplicate_of IS NULL
            ORDER BY s.impact DESC, n.id DESC
            LIMIT ?
            """,
            (_cutoff_iso(window_hours), limit),
        )
        rows = await cursor.fetchall()
        return [_row_to_candidate(row) for row in rows]

    # --- service_state (служебные отметки: анонсы сессий, утренний дайджест) ---

    async def get_state(self, key: str) -> str | None:
        cursor = await self.conn.execute("SELECT value FROM service_state WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return row["value"] if row else None

    async def set_state(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO service_state (key, value) VALUES (?, ?)", (key, value)
        )
        await self.conn.commit()

    async def calendar_events_between(self, start_iso: str, end_iso: str) -> list[CalendarEvent]:
        cursor = await self.conn.execute(
            "SELECT * FROM calendar_events WHERE event_time >= ? AND event_time < ? ORDER BY event_time",
            (start_iso, end_iso),
        )
        rows = await cursor.fetchall()
        return [_row_to_calendar_event(row) for row in rows]

    # --- subscribers ---

    async def upsert_subscriber(
        self,
        chat_id: int,
        username: str | None,
        first_name: str | None,
        is_owner: bool,
        default_min_impact: int,
    ) -> None:
        """Регистрация/реактивация подписчика; личные настройки не сбрасываются."""
        await self.conn.execute(
            """
            INSERT INTO subscribers (chat_id, username, first_name, is_active, is_owner, min_impact, joined_at)
            VALUES (?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE
            SET username = excluded.username, first_name = excluded.first_name,
                is_active = 1, is_owner = excluded.is_owner
            """,
            (chat_id, username, first_name, int(is_owner), default_min_impact, utc_now_iso()),
        )
        await self.conn.commit()

    async def get_subscriber(self, chat_id: int) -> Subscriber | None:
        cursor = await self.conn.execute("SELECT * FROM subscribers WHERE chat_id = ?", (chat_id,))
        row = await cursor.fetchone()
        return _row_to_subscriber(row) if row else None

    async def get_active_subscribers(self) -> list[Subscriber]:
        cursor = await self.conn.execute("SELECT * FROM subscribers WHERE is_active = 1 ORDER BY chat_id")
        rows = await cursor.fetchall()
        return [_row_to_subscriber(row) for row in rows]

    async def set_subscriber_active(self, chat_id: int, is_active: bool) -> None:
        await self.conn.execute(
            "UPDATE subscribers SET is_active = ? WHERE chat_id = ?", (int(is_active), chat_id)
        )
        await self.conn.commit()

    async def set_min_impact(self, chat_id: int, min_impact: int) -> bool:
        cursor = await self.conn.execute(
            "UPDATE subscribers SET min_impact = ? WHERE chat_id = ?", (min_impact, chat_id)
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def set_muted_categories(self, chat_id: int, muted: list[str]) -> bool:
        cursor = await self.conn.execute(
            "UPDATE subscribers SET muted_categories = ? WHERE chat_id = ?",
            (json.dumps(muted, ensure_ascii=False), chat_id),
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def set_quiet_hours(self, chat_id: int, quiet_hours: str | None) -> bool:
        cursor = await self.conn.execute(
            "UPDATE subscribers SET quiet_hours = ? WHERE chat_id = ?", (quiet_hours, chat_id)
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    # --- deliveries ---

    async def record_delivery(self, news_item_id: int, chat_id: int, tg_message_id: int | None) -> None:
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO deliveries (news_item_id, chat_id, delivered_at, tg_message_id)
            VALUES (?, ?, ?, ?)
            """,
            (news_item_id, chat_id, utc_now_iso(), tg_message_id),
        )
        await self.conn.commit()

    async def delivery_exists(self, news_item_id: int, chat_id: int) -> bool:
        cursor = await self.conn.execute(
            "SELECT 1 FROM deliveries WHERE news_item_id = ? AND chat_id = ?", (news_item_id, chat_id)
        )
        return await cursor.fetchone() is not None

    async def deliveries_last_hour(self, chat_id: int) -> int:
        cursor = await self.conn.execute(
            "SELECT COUNT(*) FROM deliveries WHERE chat_id = ? AND delivered_at >= ?",
            (chat_id, _cutoff_iso(1)),
        )
        row = await cursor.fetchone()
        return int(row[0])

    # --- sources: управление владельцем ---

    async def source_enabled(self, source_id: int) -> bool:
        cursor = await self.conn.execute("SELECT enabled FROM sources WHERE id = ?", (source_id,))
        row = await cursor.fetchone()
        return bool(row["enabled"]) if row else False

    async def set_source_enabled(self, source_id: int, enabled: bool) -> bool:
        cursor = await self.conn.execute(
            "UPDATE sources SET enabled = ? WHERE id = ?", (int(enabled), source_id)
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def list_sources_with_counts(self) -> list[tuple[int, str, str, bool, int]]:
        """(id, type, title, enabled, собрано за 24ч) по всем источникам."""
        cursor = await self.conn.execute(
            """
            SELECT s.id, s.type, s.title, s.enabled,
                   (SELECT COUNT(*) FROM news_items n
                    WHERE n.source_id = s.id AND n.collected_at >= ?) AS cnt
            FROM sources s ORDER BY s.id
            """,
            (_cutoff_iso(24),),
        )
        rows = await cursor.fetchall()
        return [(r["id"], r["type"], r["title"], bool(r["enabled"]), r["cnt"]) for r in rows]

    # --- calendar_events (Ф3) ---

    async def upsert_calendar_event(
        self,
        external_key: str,
        title: str,
        country: str,
        impact: str,
        event_time: str,
        forecast: str | None,
        previous: str | None,
        actual: str | None,
    ) -> None:
        """Флаги анонсов при повторном апсерте не сбрасываются; actual не затирается пустым."""
        await self.conn.execute(
            """
            INSERT INTO calendar_events
              (external_key, title, country, impact, event_time, forecast, previous, actual)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(external_key) DO UPDATE SET
              event_time = excluded.event_time,
              forecast = excluded.forecast,
              previous = excluded.previous,
              actual = COALESCE(excluded.actual, calendar_events.actual)
            """,
            (external_key, title, country, impact, event_time, forecast, previous, actual),
        )
        await self.conn.commit()

    async def calendar_pending(self) -> list[CalendarEvent]:
        """События, по которым ещё не отправлен результат."""
        cursor = await self.conn.execute(
            "SELECT * FROM calendar_events WHERE result_sent = 0 ORDER BY event_time"
        )
        rows = await cursor.fetchall()
        return [_row_to_calendar_event(row) for row in rows]

    async def set_calendar_flag(self, event_id: int, flag: str) -> None:
        if flag not in ("announced_60", "announced_5", "result_sent"):
            raise ValueError(f"Неизвестный флаг календаря: {flag}")
        await self.conn.execute(
            f"UPDATE calendar_events SET {flag} = 1 WHERE id = ?", (event_id,)  # noqa: S608 — flag из белого списка
        )
        await self.conn.commit()

    # --- статистика для /status ---

    async def stats_24h(self, chat_id: int) -> tuple[int, int, int]:
        """(собрано, уникальных, доставлено этому подписчику) за последние 24 часа."""
        cutoff = _cutoff_iso(24)
        cursor = await self.conn.execute(
            "SELECT COUNT(*) FROM news_items WHERE collected_at >= ?", (cutoff,)
        )
        collected = int((await cursor.fetchone())[0])
        cursor = await self.conn.execute(
            "SELECT COUNT(*) FROM news_items WHERE collected_at >= ? AND duplicate_of IS NULL", (cutoff,)
        )
        unique = int((await cursor.fetchone())[0])
        cursor = await self.conn.execute(
            "SELECT COUNT(*) FROM deliveries WHERE chat_id = ? AND delivered_at >= ?", (chat_id, cutoff)
        )
        delivered = int((await cursor.fetchone())[0])
        return collected, unique, delivered
