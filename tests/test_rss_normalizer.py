"""§11: нормализация RSS — entry без published → now; HTML в summary вычищен; будущее → now."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser

from src.collectors.rss_poller import clean_html, entry_to_raw
from src.config import FeedConfig

FIXTURE = Path(__file__).parent / "fixtures" / "sample_rss.xml"
FEED = FeedConfig(url="https://example.com/rss", title="Test Feed")


def parse_entries() -> dict[str, dict]:
    parsed = feedparser.parse(str(FIXTURE))
    return {entry["id"]: entry for entry in parsed.entries}


def test_entry_with_published_date_parsed_as_utc() -> None:
    raw = entry_to_raw(parse_entries()["etf-1"], FEED)
    assert raw is not None
    assert raw.published_at == datetime(2025, 8, 5, 10, 0, 0, tzinfo=timezone.utc)


def test_entry_without_published_gets_now() -> None:
    raw = entry_to_raw(parse_entries()["nodate-1"], FEED)
    assert raw is not None
    assert abs(datetime.now(timezone.utc) - raw.published_at) < timedelta(seconds=60)


def test_future_published_clamped_to_now() -> None:
    raw = entry_to_raw(parse_entries()["future-1"], FEED)
    assert raw is not None
    assert raw.published_at <= datetime.now(timezone.utc)


def test_html_stripped_from_summary() -> None:
    raw = entry_to_raw(parse_entries()["etf-1"], FEED)
    assert raw is not None
    assert raw.content == 'The SEC approved a spot "ETF" today.'


def test_clean_html_collapses_whitespace_and_entities() -> None:
    assert clean_html("<p>Hello&nbsp;&amp;   <b>world</b></p>") == "Hello & world"


def test_entry_fields_mapping() -> None:
    raw = entry_to_raw(parse_entries()["etf-1"], FEED)
    assert raw is not None
    assert raw.source_type == "rss"
    assert raw.source_identifier == FEED.url
    assert raw.external_id == "etf-1"
    assert raw.url == "https://example.com/etf"
    assert raw.title == "Bitcoin ETF approved by SEC"
