"""§11 Ф3: парсер FF XML (фикстура → корректный upsert), числовое сравнение «0.2%», окна планировщика."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.collectors.ff_calendar import (
    compare_actual,
    due_stage,
    parse_calendar_xml,
    parse_numeric,
)
from src.db import Database
from src.models import CalendarEvent, iso_utc

FIXTURE = (Path(__file__).parent / "fixtures" / "ff_sample.xml").read_bytes()


def make_event(minutes_from_now: float, **overrides: object) -> CalendarEvent:
    params: dict = dict(
        external_key="k",
        title="CPI y/y",
        country="USD",
        impact="high",
        event_time=iso_utc(datetime.now(timezone.utc) + timedelta(minutes=minutes_from_now)),
        forecast="0.2%",
    )
    params.update(overrides)
    return CalendarEvent(**params)


# --- парсер XML ---

def test_parse_filters_high_usd_eur_cny_only() -> None:
    events = parse_calendar_xml(FIXTURE)
    titles = {event.title for event in events}
    assert titles == {"Non-Farm Employment Change", "CPI y/y"}  # NZD, Low и All Day отсеяны


def test_parse_event_time_is_utc() -> None:
    events = {e.title: e for e in parse_calendar_xml(FIXTURE)}
    assert events["Non-Farm Employment Change"].event_time == "2026-08-07T12:30:00Z"
    assert events["CPI y/y"].event_time == "2026-08-06T09:00:00Z"


def test_parse_fields_mapping() -> None:
    nfp = {e.title: e for e in parse_calendar_xml(FIXTURE)}["Non-Farm Employment Change"]
    assert nfp.country == "USD"
    assert nfp.forecast == "85K"
    assert nfp.previous == "73K"
    assert nfp.actual is None
    assert nfp.external_key == "Non-Farm Employment Change|USD|2026-08-07T12:30:00Z"


async def test_upsert_preserves_flags(db: Database) -> None:
    event = parse_calendar_xml(FIXTURE)[0]
    for _ in range(2):
        await db.upsert_calendar_event(
            event.external_key, event.title, event.country, event.impact,
            event.event_time, event.forecast, event.previous, event.actual,
        )
    stored = (await db.calendar_pending())[0]
    assert stored.id is not None
    await db.set_calendar_flag(stored.id, "announced_60")
    # повторный апсерт (следующая итерация поллера) не должен сбросить флаг
    await db.upsert_calendar_event(
        event.external_key, event.title, event.country, event.impact,
        event.event_time, "90K", event.previous, None,
    )
    updated = (await db.calendar_pending())[0]
    assert updated.announced_60
    assert updated.forecast == "90K"


# --- числовое сравнение ---

def test_parse_numeric_formats() -> None:
    assert parse_numeric("0.2%") == 0.2
    assert parse_numeric("-4.0%") == -4.0
    assert parse_numeric("85K") == 85_000
    assert parse_numeric("2.5M") == 2_500_000
    assert parse_numeric("54.0") == 54.0
    assert parse_numeric("1,200K") == 1_200_000
    assert parse_numeric("нет данных") is None
    assert parse_numeric(None) is None


def test_compare_actual_verdicts() -> None:
    assert compare_actual("0.3%", "0.2%") == "выше прогноза"
    assert compare_actual("0.1%", "0.2%") == "ниже прогноза"
    assert compare_actual("0.2%", "0.2%") == "в рамках прогноза"
    assert compare_actual("90K", "85K") == "выше прогноза"
    assert compare_actual("текст", "0.2%") is None
    assert compare_actual(None, "0.2%") is None


# --- окна планировщика ---

def test_announce_60_window() -> None:
    now = datetime.now(timezone.utc)
    assert due_stage(make_event(60), now) == "announce_60"
    assert due_stage(make_event(56), now) == "announce_60"
    assert due_stage(make_event(70), now) is None
    assert due_stage(make_event(60, announced_60=True), now) is None


def test_announce_5_window() -> None:
    now = datetime.now(timezone.utc)
    assert due_stage(make_event(4), now) == "announce_5"
    assert due_stage(make_event(10), now) is None
    assert due_stage(make_event(4, announced_5=True), now) is None


def test_result_when_actual_present() -> None:
    now = datetime.now(timezone.utc)
    assert due_stage(make_event(-3, actual="0.3%"), now) == "result"
    assert due_stage(make_event(-3), now) is None  # actual ещё нет — ждём


def test_expire_after_90_minutes_without_actual() -> None:
    now = datetime.now(timezone.utc)
    assert due_stage(make_event(-91), now) == "expire"
    assert due_stage(make_event(-89), now) is None
