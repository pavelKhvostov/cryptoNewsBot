"""M3 — RSS-коллектор: опрос фидов каждые rss_seconds, ETag/Last-Modified кэш в памяти."""
from __future__ import annotations

import asyncio
import html
import logging
import re
from datetime import datetime, timezone
from typing import Any

import feedparser
import httpx

from src.config import Config, FeedConfig
from src.delivery import templates
from src.models import RawItem
from src.ops.health import HealthMonitor

log = logging.getLogger(__name__)

USER_AGENT = "SentinelBot/1.0"
REQUEST_TIMEOUT = 10.0
ALERT_FAILURES_THRESHOLD = 10  # ≥10 подряд → алерт владельцу (Фаза 4), пока лог error

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")


def clean_html(text: str) -> str:
    """Убрать HTML-теги и entity, схлопнуть пробелы."""
    return _WHITESPACE.sub(" ", html.unescape(_TAG.sub(" ", text))).strip()


def entry_published_at(entry: dict[str, Any]) -> datetime:
    """published_parsed (UTC), при отсутствии — now; время в будущем → now."""
    now = datetime.now(timezone.utc)
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return now
    published = datetime(*parsed[:6], tzinfo=timezone.utc)
    return now if published > now else published


def entry_to_raw(entry: dict[str, Any], feed: FeedConfig) -> RawItem | None:
    title = clean_html(entry.get("title", ""))
    if not title:
        return None
    return RawItem(
        source_type="rss",
        source_identifier=feed.url,
        external_id=entry.get("id") or entry.get("link"),
        url=entry.get("link"),
        title=title,
        content=clean_html(entry.get("summary", "")),
        published_at=entry_published_at(entry),
    )


class RssPoller:
    def __init__(
        self,
        config: Config,
        queue: "asyncio.Queue[RawItem]",
        ops: HealthMonitor | None = None,
    ) -> None:
        self._config = config
        self._queue = queue
        self._ops = ops
        self._cache: dict[str, tuple[str | None, str | None]] = {}  # url -> (etag, last_modified)
        self._failures: dict[str, int] = {}

    async def run(self) -> None:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        ) as client:
            while True:
                any_success = False
                for feed in self._config.rss_feeds:
                    try:
                        await self._poll_feed(client, feed)
                        self._failures[feed.url] = 0
                        any_success = True
                    except Exception as exc:  # фид не должен ронять процесс
                        failures = self._failures.get(feed.url, 0) + 1
                        self._failures[feed.url] = failures
                        log.warning("RSS %s: %s (неудач подряд: %d)", feed.title, exc, failures)
                        if failures == ALERT_FAILURES_THRESHOLD:
                            log.error("RSS %s: %d неудач подряд", feed.title, failures)
                            if self._ops is not None:
                                await self._ops.alert(
                                    templates.RSS_FEED_ALERT.format(title=feed.title, failures=failures),
                                    key=f"rss-feed:{feed.url}",
                                )
                if any_success and self._ops is not None:
                    self._ops.beat("RSS")
                await asyncio.sleep(self._config.intervals.rss_seconds)

    async def _poll_feed(self, client: httpx.AsyncClient, feed: FeedConfig) -> None:
        headers: dict[str, str] = {}
        etag, last_modified = self._cache.get(feed.url, (None, None))
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        response = await client.get(feed.url, headers=headers)
        if response.status_code == 304:
            return
        response.raise_for_status()
        self._cache[feed.url] = (response.headers.get("ETag"), response.headers.get("Last-Modified"))

        parsed = feedparser.parse(response.content)
        if parsed.bozo:
            log.warning("RSS %s: битый XML (%s), обрабатываю распарсенное", feed.title, parsed.bozo_exception)
        for entry in parsed.entries:
            raw = entry_to_raw(entry, feed)
            if raw is not None:
                await self._queue.put(raw)
