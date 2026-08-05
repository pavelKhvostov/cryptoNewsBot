"""Нормализация: RawItem → NewsItem, хэш нормализованного заголовка."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone

from src.models import NewsItem, RawItem, iso_utc

_NON_WORD = re.compile(r"[^\w\s]+")
_WHITESPACE = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """NFC, lowercase, без пунктуации/эмодзи/двойных пробелов — база для content_hash."""
    text = unicodedata.normalize("NFC", title).lower()
    text = _NON_WORD.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def content_hash(title: str) -> str:
    return hashlib.sha256(normalize_title(title).encode("utf-8")).hexdigest()


def normalize(raw: RawItem, source_id: int) -> NewsItem:
    now = datetime.now(timezone.utc)
    return NewsItem(
        source_id=source_id,
        external_id=raw.external_id,
        url=raw.url,
        title=raw.title,
        content=raw.content,
        published_at=iso_utc(raw.published_at),
        collected_at=iso_utc(now),
        content_hash=content_hash(raw.title),
    )
