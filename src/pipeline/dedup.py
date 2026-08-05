"""M6 — дедупликация в окне 24ч.

Шаг 1 (Фаза 1): точный sha256-хэш нормализованного заголовка.
Шаг 2 (Фаза 2): rapidfuzz token_set_ratio ≥ fuzzy_threshold; сравниваем только
при совпадении хотя бы одного «якорного» токена (длина ≥ 4).
"""
from __future__ import annotations

import logging

from rapidfuzz import fuzz

from src.db import Database
from src.models import NewsItem
from src.pipeline.normalizer import normalize_title

log = logging.getLogger(__name__)

ANCHOR_TOKEN_MIN_LEN = 4


def _anchor_tokens(normalized: str) -> set[str]:
    return {token for token in normalized.split() if len(token) >= ANCHOR_TOKEN_MIN_LEN}


def is_fuzzy_duplicate(title_a: str, title_b: str, threshold: int) -> bool:
    """Нечёткое совпадение нормализованных заголовков (для тестов и шага 2)."""
    norm_a, norm_b = normalize_title(title_a), normalize_title(title_b)
    anchors_a = _anchor_tokens(norm_a)
    if anchors_a and not (anchors_a & _anchor_tokens(norm_b)):
        return False
    return fuzz.token_set_ratio(norm_a, norm_b) >= threshold


async def check_duplicate(
    db: Database, item: NewsItem, window_hours: int, fuzzy_threshold: int | None = None
) -> int | None:
    """Если в окне есть оригинал-двойник — пометить item дубликатом и вернуть id оригинала.

    fuzzy_threshold=None отключает шаг 2 (режим Фазы 1).
    """
    if item.id is None:
        raise ValueError("NewsItem без id: сначала insert_news_item")

    # Шаг 1: точный хэш
    matches = await db.find_by_hash(item.content_hash, window_hours)
    originals = [m.id for m in matches if m.id is not None and m.id != item.id and m.duplicate_of is None]
    if originals:
        original_id = min(originals)
        await db.mark_duplicate(item.id, original_id)
        log.debug("Дубликат (хэш) #%d → оригинал #%d", item.id, original_id)
        return original_id

    # Шаг 2: нечёткое сравнение с заголовками оригиналов окна
    if fuzzy_threshold is None:
        return None
    for other_id, other_title in await db.recent_titles(window_hours):
        if other_id == item.id:
            continue
        if is_fuzzy_duplicate(item.title, other_title, fuzzy_threshold):
            await db.mark_duplicate(item.id, other_id)
            log.debug("Дубликат (fuzzy) #%d → оригинал #%d", item.id, other_id)
            return other_id
    return None
