"""Ф3: маппинг поста CryptoPanic API → RawItem."""
from __future__ import annotations

from datetime import datetime, timezone

from src.collectors.cryptopanic import post_to_raw


def test_post_mapped_to_raw_item() -> None:
    raw = post_to_raw(
        {
            "id": 123456,
            "title": "Bitcoin breaks above $65K",
            "url": "https://cryptopanic.com/news/123456/",
            "published_at": "2026-08-05T14:30:00Z",
        }
    )
    assert raw is not None
    assert raw.source_type == "cryptopanic"
    assert raw.external_id == "123456"
    assert raw.url == "https://cryptopanic.com/news/123456/"
    assert raw.title == "Bitcoin breaks above $65K"
    assert raw.content == ""
    assert raw.published_at == datetime(2026, 8, 5, 14, 30, tzinfo=timezone.utc)


def test_post_without_title_or_id_skipped() -> None:
    assert post_to_raw({"id": 1, "title": ""}) is None
    assert post_to_raw({"title": "No id"}) is None


def test_bad_published_at_falls_back_to_now() -> None:
    raw = post_to_raw({"id": 2, "title": "News", "published_at": "мусор"})
    assert raw is not None
    assert raw.published_at.tzinfo is not None
