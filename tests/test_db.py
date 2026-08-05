"""DAO: UNIQUE-конфликты, upsert подписчика, статусы."""
from __future__ import annotations

from src.db import Database
from src.models import Score, utc_now_iso
from src.pipeline.normalizer import normalize
from tests.conftest import make_raw


async def test_insert_duplicate_external_id_returns_none(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    item = normalize(make_raw("Some news", "same-id"), source_id)
    assert await db.insert_news_item(item) is not None
    again = normalize(make_raw("Some news updated", "same-id"), source_id)
    assert await db.insert_news_item(again) is None


async def test_upsert_source_is_idempotent(db: Database) -> None:
    first = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    second = await db.upsert_source("rss", "https://example.com/rss", "Feed v2")
    assert first == second


async def test_upsert_subscriber_keeps_min_impact(db: Database) -> None:
    await db.upsert_subscriber(1, "user", "User", is_owner=False, default_min_impact=6)
    assert await db.set_min_impact(1, 8)
    await db.upsert_subscriber(1, "user", "User", is_owner=False, default_min_impact=6)
    subscriber = await db.get_subscriber(1)
    assert subscriber is not None
    assert subscriber.min_impact == 8
    assert subscriber.is_active


async def test_stop_start_toggles_active(db: Database) -> None:
    await db.upsert_subscriber(1, None, None, is_owner=False, default_min_impact=6)
    await db.set_subscriber_active(1, False)
    assert await db.get_active_subscribers() == []
    await db.upsert_subscriber(1, None, None, is_owner=False, default_min_impact=6)
    assert len(await db.get_active_subscribers()) == 1


async def test_save_score_marks_item_scored(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    item = normalize(make_raw("Exchange hacked", "1"), source_id)
    item.id = await db.insert_news_item(item)
    await db.save_score(
        Score(
            news_item_id=item.id,
            impact=9,
            category="hack",
            sentiment="neutral",
            coins=["BTC"],
            summary_ru="Взлом биржи",
            scored_by="keywords",
            scored_at=utc_now_iso(),
        )
    )
    candidates = await db.get_scored_items()
    assert len(candidates) == 1
    assert candidates[0].item.status == "scored"
    assert candidates[0].score.coins == ["BTC"]
    assert candidates[0].source_title == "Feed"


async def test_muted_categories_and_quiet_hours_roundtrip(db: Database) -> None:
    await db.upsert_subscriber(1, None, None, is_owner=False, default_min_impact=6)
    await db.set_muted_categories(1, ["whale", "other"])
    await db.set_quiet_hours(1, "23-08")
    subscriber = await db.get_subscriber(1)
    assert subscriber is not None
    assert subscriber.muted_categories == ["whale", "other"]
    assert subscriber.quiet_hours == "23-08"
    await db.set_quiet_hours(1, None)
    subscriber = await db.get_subscriber(1)
    assert subscriber is not None and subscriber.quiet_hours is None


async def test_source_enable_toggle(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    assert await db.source_enabled(source_id)
    assert await db.set_source_enabled(source_id, False)
    assert not await db.source_enabled(source_id)
    rows = await db.list_sources_with_counts()
    assert rows[0][0] == source_id and rows[0][3] is False


async def test_digest_24h_orders_by_impact_and_skips_duplicates(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    impacts = {"low": 4, "mid": 7, "top": 9}
    ids = {}
    for name, impact in impacts.items():
        item = normalize(make_raw(f"News {name}", name), source_id)
        item.id = await db.insert_news_item(item)
        ids[name] = item.id
        await db.save_score(
            Score(
                news_item_id=item.id, impact=impact, category="market", sentiment="neutral",
                coins=[], summary_ru=f"News {name}", scored_by="keywords", scored_at=utc_now_iso(),
            )
        )
    # дубликат не должен попасть в дайджест
    dup = normalize(make_raw("News top!!!", "dup"), source_id)
    dup.id = await db.insert_news_item(dup)
    await db.mark_duplicate(dup.id, ids["top"])

    candidates = await db.digest_24h()
    assert [c.score.impact for c in candidates] == [9, 7, 4]
    assert all(c.item.duplicate_of is None for c in candidates)


async def test_delivery_recorded_once(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    await db.upsert_subscriber(1, None, None, is_owner=False, default_min_impact=6)
    item = normalize(make_raw("News", "1"), source_id)
    item.id = await db.insert_news_item(item)
    await db.record_delivery(item.id, 1, 100)
    await db.record_delivery(item.id, 1, 101)
    assert await db.deliveries_last_hour(1) == 1
    assert await db.delivery_exists(item.id, 1)
