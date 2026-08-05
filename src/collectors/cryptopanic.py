"""M4 — поллер CryptoPanic (Ф3). Работает только при заполненном CRYPTOPANIC_TOKEN.

Внимание: с 2026 года API CryptoPanic платный (от $50/нед) — коллектор написан
по спецификации и включится автоматически, если токен появится в .env.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from src.config import Config
from src.models import RawItem
from src.ops.health import HealthMonitor

log = logging.getLogger(__name__)

API_URL = "https://cryptopanic.com/api/developer/v2/posts/"
REQUEST_TIMEOUT = 15.0
SOURCE_IDENTIFIER = "cryptopanic"


def post_to_raw(post: dict[str, Any]) -> RawItem | None:
    """Маппинг поста API → RawItem; без title или id — пропуск."""
    title = str(post.get("title") or "").strip()
    post_id = post.get("id")
    if not title or post_id is None:
        return None
    published_raw = str(post.get("published_at") or "")
    try:
        published = datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
    except ValueError:
        published = datetime.now(timezone.utc)
    return RawItem(
        source_type="cryptopanic",
        source_identifier=SOURCE_IDENTIFIER,
        external_id=str(post_id),
        url=post.get("url"),
        title=title,
        content="",
        published_at=published,
    )


class CryptopanicPoller:
    def __init__(
        self,
        config: Config,
        queue: "asyncio.Queue[RawItem]",
        ops: HealthMonitor | None = None,
    ) -> None:
        self._config = config
        self._queue = queue
        self._ops = ops

    async def run(self) -> None:
        if not self._config.cryptopanic_token:
            raise RuntimeError("CryptopanicPoller запущен без CRYPTOPANIC_TOKEN")
        interval = self._config.intervals.cryptopanic_seconds
        backoff_until_hour_end = False
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
            while True:
                try:
                    response = await client.get(
                        API_URL,
                        params={"auth_token": self._config.cryptopanic_token, "public": "true"},
                    )
                    if response.status_code == 429:
                        if not backoff_until_hour_end:
                            interval *= 2  # удвоить интервал до конца часа
                            backoff_until_hour_end = True
                            log.warning("CryptoPanic 429 — интервал удвоен до %dс до конца часа", interval)
                    elif response.status_code != 200:
                        log.warning("CryptoPanic HTTP %d — пропуск итерации", response.status_code)
                    else:
                        for post in response.json().get("results", []):
                            raw = post_to_raw(post)
                            if raw is not None:
                                await self._queue.put(raw)
                        if self._ops is not None:
                            self._ops.beat("CryptoPanic")
                except Exception as exc:  # не-JSON, сеть и т.п.
                    log.warning("CryptoPanic: %s", exc)
                if backoff_until_hour_end and datetime.now(timezone.utc).minute == 0:
                    interval = self._config.intervals.cryptopanic_seconds
                    backoff_until_hour_end = False
                await asyncio.sleep(interval)
