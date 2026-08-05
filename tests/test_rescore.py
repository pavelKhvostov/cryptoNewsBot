"""Пере-оценка бэклога: keyword-оценки апгрейдятся до LLM, статусы не ломаются."""
from __future__ import annotations

import pytest

from src.db import Database
from src.main import rescore_batch
from src.models import Score, utc_now_iso
from src.pipeline.normalizer import normalize
from src.pipeline.scorer import LlmScorer, Scorer
from tests.conftest import make_raw
from tests.test_llm_scorer import VALID_RESPONSE, make_config


async def seed_keyword_item(db: Database, external_id: str, status: str = "scored") -> int:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    item = normalize(make_raw(f"News {external_id}", external_id), source_id)
    item.id = await db.insert_news_item(item)
    await db.save_score(
        Score(
            news_item_id=item.id, impact=7, category="market", sentiment="neutral",
            coins=[], summary_ru=f"News {external_id}", scored_by="keywords", scored_at=utc_now_iso(),
        )
    )
    if status != "scored":
        await db.set_status(item.id, status)
    return item.id


async def test_rescore_upgrades_keyword_scores(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    item_id = await seed_keyword_item(db, "a1")

    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        return VALID_RESPONSE

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    processed = await rescore_batch(db, Scorer(make_config()), attempts={})
    assert processed == 1
    candidates = await db.get_scored_items()
    assert candidates[0].score.scored_by == "llm"
    assert candidates[0].score.summary_ru == "ФРС сохранила ставку."
    assert candidates[0].item.id == item_id


async def test_rescore_does_not_resurrect_delivered(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    item_id = await seed_keyword_item(db, "a2", status="delivered")

    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        return VALID_RESPONSE

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    await rescore_batch(db, Scorer(make_config()), attempts={})
    stored = await db.get_news_item(item_id)
    assert stored is not None
    assert stored.status == "delivered"  # не вернулась в очередь отправки
    assert (await db.get_scored_items()) == []


async def test_rescore_gives_up_after_max_attempts(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    await seed_keyword_item(db, "a3")

    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        raise RuntimeError("HTTP 500")

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    scorer = Scorer(make_config())
    attempts: dict[int, int] = {}
    assert await rescore_batch(db, scorer, attempts) == 1
    assert await rescore_batch(db, scorer, attempts) == 1
    assert await rescore_batch(db, scorer, attempts) == 0  # 2 неудачи — больше не трогаем


async def test_llm_scored_items_not_rescored(db: Database) -> None:
    source_id = await db.upsert_source("rss", "https://example.com/rss", "Feed")
    item = normalize(make_raw("LLM news", "b1"), source_id)
    item.id = await db.insert_news_item(item)
    await db.save_score(
        Score(
            news_item_id=item.id, impact=7, category="market", sentiment="neutral",
            coins=[], summary_ru="Уже по-русски", scored_by="llm", scored_at=utc_now_iso(),
        )
    )
    assert await db.keyword_scored_recent() == []
