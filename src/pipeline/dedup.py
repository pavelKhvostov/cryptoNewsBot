"""M6 — дедупликация. Фаза 1: точный sha256-хэш нормализованного заголовка в окне 24ч.

Фаза 2 добавит нечёткое сравнение rapidfuzz token_set_ratio ≥ fuzzy_threshold.
"""
from __future__ import annotations

import logging

from src.db import Database
from src.models import NewsItem

log = logging.getLogger(__name__)


async def check_duplicate(db: Database, item: NewsItem, window_hours: int) -> int | None:
    """Если в окне есть оригинал с тем же хэшем — пометить item дубликатом и вернуть id оригинала."""
    if item.id is None:
        raise ValueError("NewsItem без id: сначала insert_news_item")
    matches = await db.find_by_hash(item.content_hash, window_hours)
    originals = [m for m in matches if m.id != item.id and m.duplicate_of is None]
    if not originals:
        return None
    original_id = min(m.id for m in originals if m.id is not None)
    await db.mark_duplicate(item.id, original_id)
    log.debug("Дубликат #%d → оригинал #%d", item.id, original_id)
    return original_id
