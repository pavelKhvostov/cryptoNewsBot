"""§11: по кейсу на каждую строку таблицы KEYWORD_RULES §6.3 + «ничего не совпало»."""
from __future__ import annotations

import pytest

from src.pipeline.normalizer import normalize
from src.pipeline.scorer import keyword_score, score_item
from tests.conftest import make_raw


@pytest.mark.parametrize(
    ("text", "impact", "category"),
    [
        ("Protocol exploit: $10M drained from bridge", 9, "hack"),
        ("Регулятор подал иск против биржи", 7, "regulation"),
        ("BlackRock launches spot Bitcoin ETF", 7, "etf_institutional"),
        ("Powell hints at rate cut after CPI data", 8, "macro"),
        ("Coinbase announces listing of new token", 6, "listing"),
        ("Whale moved 10,000 BTC to exchange", 6, "whale"),
        ("FTX bankruptcy proceedings continue", 9, "market"),
        ("New partnership with Visa announced", 4, "market"),
        ("Обычный пост о погоде и котиках", 2, "other"),
    ],
)
def test_keyword_rules(text: str, impact: int, category: str) -> None:
    assert keyword_score(text) == (impact, category)


def test_multiple_matches_takes_max_impact() -> None:
    # regulation (7) + hack (9) → берётся максимальный impact и его категория
    assert keyword_score("SEC investigates exchange after hack") == (9, "hack")


def test_score_item_fields() -> None:
    item = normalize(make_raw("Exchange hacked, funds drained", "1", content="Details inside"), 1)
    item.id = 42
    score = score_item(item, source_trust="news")
    assert score.news_item_id == 42
    assert (score.impact, score.category) == (9, "hack")
    assert score.sentiment == "neutral"
    assert score.coins == []
    assert score.summary_ru == item.title
    assert score.scored_by == "keywords"


def test_opinion_source_impact_capped_at_7() -> None:
    item = normalize(make_raw("Exchange hacked, funds drained", "1"), 1)
    item.id = 1
    score = score_item(item, source_trust="opinion")
    assert score.impact == 7  # сигнальные каналы не могут генерить 🚨


def test_summary_truncated_to_250() -> None:
    item = normalize(make_raw("A" * 400, "1"), 1)
    item.id = 1
    score = score_item(item, source_trust="news")
    assert len(score.summary_ru) == 250
