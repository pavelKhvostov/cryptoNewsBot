"""Сессии: метка по времени МСК, окна анонсов, сообщение открытия, service_state."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from src.db import Database
from src.delivery.sessions import announcement_action, label_key_for
from src.delivery.templates import session_open_message
from src.models import CalendarEvent

MSK = ZoneInfo("Europe/Moscow")


def msk(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 8, 6, hour, minute, tzinfo=MSK)


def test_label_boundaries() -> None:
    assert label_key_for(2, 59) == "offhours"
    assert label_key_for(3, 0) == "asia"
    assert label_key_for(9, 59) == "asia"
    assert label_key_for(10, 0) == "europe"
    assert label_key_for(16, 29) == "europe"
    assert label_key_for(16, 30) == "us"
    assert label_key_for(22, 59) == "us"
    assert label_key_for(23, 0) == "offhours"
    assert label_key_for(0, 30) == "offhours"


def test_announcement_action_windows() -> None:
    assert announcement_action(msk(16, 0), 16, 30) is None  # рано
    assert announcement_action(msk(16, 30), 16, 30) == "send"
    assert announcement_action(msk(16, 55), 16, 30) == "send"  # в окне 30 мин
    assert announcement_action(msk(18, 0), 16, 30) == "mark"  # опоздали (рестарт) — молча отметить


def test_session_open_message_with_events() -> None:
    event = CalendarEvent(
        external_key="k",
        title="Non-Farm Employment Change",
        country="USD",
        impact="high",
        event_time="2026-08-07T12:30:00Z",  # 15:30 МСК
        forecast="85K",
    )
    text = session_open_message("europe", [event])
    assert text.startswith("🇪🇺 <b>Открылась европейская сессия</b>")
    assert "• 15:30 МСК — Non-Farm Employment Change (USD), прогноз 85K" in text


def test_session_open_message_without_events() -> None:
    text = session_open_message("asia", [])
    assert "Важных макро-событий в эту сессию нет" in text


def make_candidate(impact: int, sentiment: str, summary: str = "Новость") -> "DeliveryCandidate":
    from src.models import DeliveryCandidate, NewsItem, Score

    item = NewsItem(
        source_id=1, external_id="x", url=None, title=summary, content="",
        published_at="2026-08-06T10:00:00Z", collected_at="2026-08-06T10:00:00Z", content_hash="h",
    )
    score = Score(
        news_item_id=1, impact=impact, category="market", sentiment=sentiment, summary_ru=summary
    )
    return DeliveryCandidate(item=item, score=score, source_title="Feed", source_is_private=False)


def test_sessions_summary_counts_mood_and_top() -> None:
    from src.delivery.templates import sessions_summary

    buckets = {
        "us": [
            make_candidate(9, "bearish", "Взлом биржи"),
            make_candidate(4, "bearish", "Мелочь"),
            make_candidate(7, "bullish", "ETF приток"),
        ],
    }
    text = sessions_summary(buckets, threshold=6)
    assert "🇺🇸 США (16:30–23:00 МСК)" in text
    assert "Новостей: 3, важных (impact ≥ 6): 2" in text
    assert "настроение: ▼ медвежье" in text
    assert "Взлом биржи — 9/10" in text
    assert "ETF приток — 7/10" in text
    assert "Мелочь" not in text  # только топ-2
    assert "🌏 Азия (03:00–10:00 МСК)" in text  # пустые сессии тоже показаны
    assert "тишина, новостей не было" in text


def test_sessions_summary_neutral_mood_on_tie() -> None:
    from src.delivery.templates import sessions_summary

    buckets = {"asia": [make_candidate(6, "bullish"), make_candidate(6, "bearish")]}
    text = sessions_summary(buckets, threshold=6)
    assert "настроение: ◆ нейтральное" in text


async def test_service_state_roundtrip(db: Database) -> None:
    assert await db.get_state("session:us") is None
    await db.set_state("session:us", "2026-08-06")
    assert await db.get_state("session:us") == "2026-08-06"
    await db.set_state("session:us", "2026-08-07")
    assert await db.get_state("session:us") == "2026-08-07"


async def test_calendar_events_between(db: Database) -> None:
    await db.upsert_calendar_event("a", "CPI y/y", "USD", "high", "2026-08-06T12:30:00Z", "0.2%", None, None)
    await db.upsert_calendar_event("b", "NFP", "USD", "high", "2026-08-07T12:30:00Z", "85K", None, None)
    events = await db.calendar_events_between("2026-08-06T00:00:00Z", "2026-08-07T00:00:00Z")
    assert [event.title for event in events] == ["CPI y/y"]
