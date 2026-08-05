"""§11: одинаковые заголовки с разной пунктуацией → duplicate; разные → оба оригиналы."""
from __future__ import annotations

from src.db import Database
from src.pipeline import dedup
from src.pipeline.normalizer import content_hash, normalize, normalize_title
from tests.conftest import make_raw


def test_normalize_title_strips_punctuation_emoji_and_spaces() -> None:
    assert normalize_title("Биткоин — вырос!!!  🚀") == "биткоин вырос"
    assert normalize_title("  SEC   Approves ETF. ") == "sec approves etf"


def test_content_hash_ignores_punctuation() -> None:
    assert content_hash("SEC approves Bitcoin ETF!") == content_hash("sec Approves bitcoin ETF???")
    assert content_hash("SEC approves Bitcoin ETF") != content_hash("SEC rejects Bitcoin ETF")


async def test_same_title_different_punctuation_is_duplicate(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")

    first = normalize(make_raw("SEC approves Bitcoin ETF!", "1"), source_id)
    first.id = await db.insert_news_item(first)
    assert await dedup.check_duplicate(db, first, 24) is None

    second = normalize(make_raw("sec Approves bitcoin ETF???", "2"), source_id)
    second.id = await db.insert_news_item(second)
    assert await dedup.check_duplicate(db, second, 24) == first.id

    stored = await db.get_news_item(second.id)
    assert stored is not None
    assert stored.status == "duplicate"
    assert stored.duplicate_of == first.id


async def test_different_titles_are_both_originals(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")

    first = normalize(make_raw("SEC approves Bitcoin ETF", "1"), source_id)
    first.id = await db.insert_news_item(first)
    assert await dedup.check_duplicate(db, first, 24) is None

    second = normalize(make_raw("Ethereum upgrade goes live", "2"), source_id)
    second.id = await db.insert_news_item(second)
    assert await dedup.check_duplicate(db, second, 24) is None

    for item in (first, second):
        stored = await db.get_news_item(item.id)
        assert stored is not None
        assert stored.duplicate_of is None


def test_fuzzy_similar_titles_detected() -> None:
    assert dedup.is_fuzzy_duplicate(
        "Binance halts withdrawals amid outage",
        "Binance halts withdrawals amid major outage!",
        85,
    )


def test_fuzzy_different_titles_not_detected() -> None:
    assert not dedup.is_fuzzy_duplicate(
        "SEC approves Bitcoin ETF",
        "Ethereum upgrade goes live on mainnet",
        85,
    )


def test_fuzzy_requires_shared_anchor_token() -> None:
    # ни одного общего токена длиной ≥4 — сравнение пропускается
    assert not dedup.is_fuzzy_duplicate(
        "Coinbase lists new token",
        "Kraken deploys new stack",
        50,
    )


async def test_fuzzy_duplicate_marked_in_db(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")

    first = normalize(make_raw("Binance halts withdrawals amid outage", "1"), source_id)
    first.id = await db.insert_news_item(first)
    assert await dedup.check_duplicate(db, first, 24, fuzzy_threshold=85) is None

    second = normalize(make_raw("Binance halts withdrawals amid major outage", "2"), source_id)
    second.id = await db.insert_news_item(second)
    assert await dedup.check_duplicate(db, second, 24, fuzzy_threshold=85) == first.id

    stored = await db.get_news_item(second.id)
    assert stored is not None
    assert stored.status == "duplicate"
    assert stored.duplicate_of == first.id


async def test_fuzzy_disabled_in_phase1_mode(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    first = normalize(make_raw("Binance halts withdrawals amid outage", "1"), source_id)
    first.id = await db.insert_news_item(first)
    second = normalize(make_raw("Binance halts withdrawals amid major outage", "2"), source_id)
    second.id = await db.insert_news_item(second)
    assert await dedup.check_duplicate(db, second, 24, fuzzy_threshold=None) is None


async def test_duplicate_links_to_first_original(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    items = []
    for index, title in enumerate(["BTC hits new high!", "BTC hits new high", "btc HITS new high..."]):
        item = normalize(make_raw(title, str(index)), source_id)
        item.id = await db.insert_news_item(item)
        await dedup.check_duplicate(db, item, 24)
        items.append(item)

    third = await db.get_news_item(items[2].id)
    assert third is not None
    assert third.duplicate_of == items[0].id
