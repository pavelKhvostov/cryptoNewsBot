"""M1 — dataclasses RawItem/NewsItem/Score/Subscriber и хелперы времени.

В БД и внутренней логике — aware UTC, ISO-8601 вида 2026-08-05T14:30:00Z.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

CATEGORIES: tuple[str, ...] = (
    "macro",
    "regulation",
    "hack",
    "whale",
    "listing",
    "etf_institutional",
    "market",
    "other",
)
SENTIMENTS: tuple[str, ...] = ("bullish", "bearish", "neutral")

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def iso_utc(dt: datetime) -> str:
    """aware datetime -> строка ISO-8601 UTC для БД."""
    return dt.astimezone(timezone.utc).strftime(_ISO_FORMAT)


def parse_iso(value: str) -> datetime:
    """Строка ISO-8601 UTC из БД -> aware datetime."""
    return datetime.strptime(value, _ISO_FORMAT).replace(tzinfo=timezone.utc)


def utc_now_iso() -> str:
    return iso_utc(datetime.now(timezone.utc))


@dataclass
class RawItem:
    """Результат коллектора до нормализации."""

    source_type: str  # 'telegram' | 'rss' | 'cryptopanic'
    source_identifier: str
    external_id: str | None
    url: str | None
    title: str
    content: str
    published_at: datetime  # aware UTC


@dataclass
class NewsItem:
    """Строка таблицы news_items."""

    source_id: int
    external_id: str | None
    url: str | None
    title: str
    content: str
    published_at: str  # ISO UTC
    collected_at: str  # ISO UTC
    content_hash: str
    duplicate_of: int | None = None
    status: str = "new"
    raw_json: str = "{}"
    id: int | None = None


@dataclass
class Score:
    """Строка таблицы scores."""

    news_item_id: int
    impact: int
    category: str
    sentiment: str
    coins: list[str] = field(default_factory=list)
    summary_ru: str = ""
    detail_ru: str = ""  # подробный пересказ по-русски (Ф2, LLM); пусто = нет
    market_ru: str = ""  # влияние на крипторынок по-русски (LLM); пусто = нет
    scored_by: str = "keywords"  # 'llm' | 'keywords'
    scored_at: str = ""


@dataclass
class Subscriber:
    """Строка таблицы subscribers."""

    chat_id: int
    username: str | None
    first_name: str | None
    is_active: bool
    is_owner: bool
    min_impact: int
    muted_categories: list[str] = field(default_factory=list)
    quiet_hours: str | None = None
    plan: str = "free"
    joined_at: str = ""


@dataclass
class DeliveryCandidate:
    """Скоренный элемент вместе с данными источника — вход sender'а."""

    item: NewsItem
    score: Score
    source_title: str
    source_is_private: bool


@dataclass
class CalendarEvent:
    """Строка таблицы calendar_events (Ф3, ForexFactory)."""

    external_key: str
    title: str
    country: str
    impact: str  # 'high' | 'medium' | 'low'
    event_time: str  # ISO UTC
    forecast: str | None = None
    previous: str | None = None
    actual: str | None = None
    announced_60: bool = False
    announced_5: bool = False
    result_sent: bool = False
    id: int | None = None
