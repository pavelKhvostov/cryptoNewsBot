from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.db import Database
from src.models import RawItem


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database()
    await database.connect(str(tmp_path / "test.db"))
    yield database
    await database.close()


def make_raw(
    title: str,
    external_id: str,
    source_type: str = "rss",
    source_identifier: str = "https://example.com/rss",
    content: str = "",
    url: str | None = "https://example.com/news",
) -> RawItem:
    return RawItem(
        source_type=source_type,
        source_identifier=source_identifier,
        external_id=external_id,
        url=url,
        title=title,
        content=content,
        published_at=datetime.now(timezone.utc),
    )
