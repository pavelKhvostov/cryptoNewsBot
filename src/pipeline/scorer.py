"""M7 — скоринг. Фаза 1: взвешенные ключевые слова (KEYWORD_RULES из config).

Фаза 2 добавит Groq LLM с фолбэком на этот же keyword-скоринг.
"""
from __future__ import annotations

from datetime import datetime, timezone

from src.config import KEYWORD_RULES
from src.models import NewsItem, Score, iso_utc

NO_MATCH_IMPACT = 2
NO_MATCH_CATEGORY = "other"
OPINION_IMPACT_CAP = 7  # сигнальные (trust=opinion) каналы не могут генерить 🚨
SUMMARY_MAX_LEN = 250


def keyword_score(text: str) -> tuple[int, str]:
    """Максимальный impact из совпавших правил; ничего не совпало → (2, 'other')."""
    best_impact = -1
    best_category = NO_MATCH_CATEGORY
    for pattern, impact, category in KEYWORD_RULES:
        if impact > best_impact and pattern.search(text):
            best_impact, best_category = impact, category
    if best_impact < 0:
        return NO_MATCH_IMPACT, NO_MATCH_CATEGORY
    return best_impact, best_category


def score_item(item: NewsItem, source_trust: str) -> Score:
    if item.id is None:
        raise ValueError("NewsItem без id: сначала insert_news_item")
    impact, category = keyword_score(f"{item.title}\n{item.content}")
    if source_trust == "opinion":
        impact = min(impact, OPINION_IMPACT_CAP)
    return Score(
        news_item_id=item.id,
        impact=impact,
        category=category,
        sentiment="neutral",
        coins=[],
        summary_ru=item.title[:SUMMARY_MAX_LEN],
        scored_by="keywords",
        scored_at=iso_utc(datetime.now(timezone.utc)),
    )
