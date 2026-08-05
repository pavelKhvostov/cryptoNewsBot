"""§11 Ф2: валидация LLM-ответа (валидный/битый/недопустимый JSON) и фолбэк на keywords."""
from __future__ import annotations

import json

import pytest

from src.config import Config, DedupConfig, Intervals, LlmConfig, ScoringConfig
from src.pipeline.normalizer import normalize
from src.pipeline.scorer import LlmScorer, Scorer, parse_llm_response
from tests.conftest import make_raw

VALID_RESPONSE = json.dumps(
    {
        "impact": 8,
        "category": "macro",
        "sentiment": "bearish",
        "coins": ["btc", "$ETH", ""],
        "summary_ru": "ФРС сохранила ставку.",
        "detail_ru": "ФРС оставила ставку без изменений. Пауэлл намекнул на паузу до конца года.",
        "market_ru": "Нейтрально-позитивно для BTC: неопределённость по ставке снята.",
    },
    ensure_ascii=False,
)


def make_config(groq_key: str | None = "test-key", max_retries: int = 1) -> Config:
    return Config(
        bot_token="123:TEST",
        tg_api_id=None,
        tg_api_hash=None,
        tg_session="sentinel",
        groq_api_key=groq_key,
        cryptopanic_token=None,
        owner_chat_id=None,
        telegram_channels=(),
        rss_feeds=(),
        intervals=Intervals(),
        scoring=ScoringConfig(),
        dedup=DedupConfig(),
        llm=LlmConfig(max_retries=max_retries),
    )


def make_item(title: str = "Fed holds rates steady", content: str = "Details"):
    item = normalize(make_raw(title, "1", content=content), 1)
    item.id = 1
    return item


# --- parse_llm_response (чистая валидация) ---

def test_valid_json_parsed() -> None:
    parsed = parse_llm_response(VALID_RESPONSE)
    assert parsed is not None
    assert parsed["impact"] == 8
    assert parsed["category"] == "macro"
    assert parsed["coins"] == ["BTC", "ETH"]  # нормализация тикеров, пустые отброшены
    assert parsed["summary_ru"] == "ФРС сохранила ставку."


def test_broken_json_rejected() -> None:
    assert parse_llm_response("это не json") is None
    assert parse_llm_response('{"impact": 8') is None


def test_invalid_category_rejected() -> None:
    bad = json.loads(VALID_RESPONSE)
    bad["category"] = "gossip"
    assert parse_llm_response(json.dumps(bad)) is None


def test_out_of_range_impact_rejected() -> None:
    bad = json.loads(VALID_RESPONSE)
    bad["impact"] = 11
    assert parse_llm_response(json.dumps(bad)) is None


def test_float_integral_impact_accepted() -> None:
    data = json.loads(VALID_RESPONSE)
    data["impact"] = 8.0
    parsed = parse_llm_response(json.dumps(data))
    assert parsed is not None and parsed["impact"] == 8


def test_empty_summary_rejected() -> None:
    bad = json.loads(VALID_RESPONSE)
    bad["summary_ru"] = "  "
    assert parse_llm_response(json.dumps(bad)) is None


# --- Scorer: LLM-путь и фолбэк ---

async def test_llm_score_used(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        return VALID_RESPONSE

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    score = await Scorer(make_config()).score(make_item(), "CoinDesk", "news")
    assert score.scored_by == "llm"
    assert score.impact == 8
    assert score.summary_ru == "ФРС сохранила ставку."
    assert "Пауэлл" in score.detail_ru
    assert "BTC" in score.market_ru


async def test_groq_500_falls_back_to_keywords(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        raise RuntimeError("HTTP 500 Internal Server Error")

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    score = await Scorer(make_config()).score(make_item("Fed rate cut expected"), "CoinDesk", "news")
    assert score.scored_by == "keywords"
    assert (score.impact, score.category) == (8, "macro")


async def test_persistent_invalid_json_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        return "мусор вместо json"

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    score = await Scorer(make_config()).score(make_item(), "CoinDesk", "news")
    assert score.scored_by == "keywords"


async def test_opinion_cap_applies_to_llm_score(monkeypatch: pytest.MonkeyPatch) -> None:
    data = json.loads(VALID_RESPONSE)
    data["impact"] = 10

    async def fake_complete(self, item, source_title, trust):  # noqa: ANN001
        return json.dumps(data)

    monkeypatch.setattr(LlmScorer, "_complete", fake_complete)
    score = await Scorer(make_config()).score(make_item(), "Сигнальный канал", "opinion")
    assert score.impact == 7  # opinion не может генерить 🚨


async def test_no_groq_key_uses_keywords() -> None:
    score = await Scorer(make_config(groq_key=None)).score(make_item("Exchange hacked"), "Feed", "news")
    assert score.scored_by == "keywords"
    assert score.category == "hack"
