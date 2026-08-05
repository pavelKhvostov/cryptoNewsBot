"""M5 — календарь ForexFactory (Ф3): поллер XML + планировщик анонсов и фактов.

Факт: времена в фиде — UTC (проверено по NFP: 12:30pm = 8:30 ET). Поле actual
фид на практике не отдаёт — логика «факт vs прогноз» оставлена по спецификации
с тихим таймаутом 90 минут.

Календарные сообщения идут в доставку напрямую (минуя LLM): синтетический
news_item + score с category=macro, impact 8 (анонсы — 7).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from src.config import Config
from src.db import Database
from src.delivery import templates
from src.models import CalendarEvent, NewsItem, Score, iso_utc, parse_iso, utc_now_iso
from src.ops.health import HealthMonitor

log = logging.getLogger(__name__)

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
REQUEST_TIMEOUT = 15.0
TRACKED_COUNTRIES = {"USD", "EUR", "CNY"}
SCHEDULER_INTERVAL = 30
RESULT_TIMEOUT_MINUTES = 90
ANNOUNCE_IMPACT = 7
RESULT_IMPACT = 8
MSK = ZoneInfo("Europe/Moscow")

_NUMBER = re.compile(r"^(-?\d+(?:\.\d+)?)\s*([%KMBT]?)$", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedEvent:
    external_key: str
    title: str
    country: str
    impact: str
    event_time: str  # ISO UTC
    forecast: str | None
    previous: str | None
    actual: str | None


def _text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    return (child.text or "").strip() if child is not None else ""


def parse_calendar_xml(content: bytes) -> list[ParsedEvent]:
    """Только impact=High и country из TRACKED_COUNTRIES; события без времени пропускаются."""
    root = ET.fromstring(content)
    events: list[ParsedEvent] = []
    for node in root.iter("event"):
        impact = _text(node, "impact").lower()
        country = _text(node, "country")
        if impact != "high" or country not in TRACKED_COUNTRIES:
            continue
        title = _text(node, "title")
        date_raw, time_raw = _text(node, "date"), _text(node, "time")
        try:
            event_dt = datetime.strptime(f"{date_raw} {time_raw}", "%m-%d-%Y %I:%M%p").replace(
                tzinfo=timezone.utc  # времена фида — UTC
            )
        except ValueError:
            continue  # "All Day", "Tentative" и прочее без конкретного времени
        event_time = iso_utc(event_dt)
        events.append(
            ParsedEvent(
                external_key=f"{title}|{country}|{event_time}",
                title=title,
                country=country,
                impact="high",
                event_time=event_time,
                forecast=_text(node, "forecast") or None,
                previous=_text(node, "previous") or None,
                actual=_text(node, "actual") or None,
            )
        )
    return events


def parse_numeric(value: str | None) -> float | None:
    """'0.2%' → 0.2, '85K' → 85000, '2.5M' → 2500000; не число → None."""
    if not value:
        return None
    match = _NUMBER.match(value.strip().replace(",", ""))
    if not match:
        return None
    number = float(match.group(1))
    multiplier = {"": 1, "%": 1, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[match.group(2).upper()]
    return number * multiplier


def compare_actual(actual: str | None, forecast: str | None) -> str | None:
    """'выше/ниже/в рамках прогноза' числовым сравнением; не парсится → None."""
    actual_num, forecast_num = parse_numeric(actual), parse_numeric(forecast)
    if actual_num is None or forecast_num is None:
        return None
    if actual_num > forecast_num:
        return "выше прогноза"
    if actual_num < forecast_num:
        return "ниже прогноза"
    return "в рамках прогноза"


def due_stage(event: CalendarEvent, now: datetime) -> str | None:
    """Какое действие пора выполнить: announce_60 | announce_5 | result | expire | None."""
    event_dt = parse_iso(event.event_time)
    minutes_left = (event_dt - now).total_seconds() / 60
    if 55 < minutes_left <= 65 and not event.announced_60:
        return "announce_60"
    if 0 < minutes_left <= 5 and not event.announced_5:
        return "announce_5"
    if minutes_left <= 0 and not event.result_sent:
        if event.actual:
            return "result"
        if minutes_left < -RESULT_TIMEOUT_MINUTES:
            return "expire"
    return None


class FfCalendar:
    """Поллер фида (600с, в горячем окне 120с) + планировщик-таск раз в 30с."""

    def __init__(
        self,
        config: Config,
        db: Database,
        source_id: int,
        ops: HealthMonitor | None = None,
    ) -> None:
        self._config = config
        self._db = db
        self._source_id = source_id
        self._ops = ops

    async def run_poller(self) -> None:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, follow_redirects=True) as client:
            while True:
                try:
                    response = await client.get(FF_URL)
                    response.raise_for_status()
                    events = parse_calendar_xml(response.content)
                    for event in events:
                        await self._db.upsert_calendar_event(
                            event.external_key,
                            event.title,
                            event.country,
                            event.impact,
                            event.event_time,
                            event.forecast,
                            event.previous,
                            event.actual,
                        )
                    log.debug("FF-календарь: %d high-событий в фиде", len(events))
                    if self._ops is not None:
                        self._ops.beat("FF-календарь")
                except Exception as exc:  # падение фида не роняет процесс
                    log.warning("FF-календарь: %s", exc)
                await asyncio.sleep(await self._poll_interval())

    async def _poll_interval(self) -> int:
        """Горячий режим — ждём actual после события или событие ближе 30 минут."""
        now = datetime.now(timezone.utc)
        for event in await self._db.calendar_pending():
            event_dt = parse_iso(event.event_time)
            minutes = (event_dt - now).total_seconds() / 60
            if -RESULT_TIMEOUT_MINUTES <= minutes <= 30:
                return self._config.intervals.ff_calendar_hot_seconds
        return self._config.intervals.ff_calendar_seconds

    async def run_scheduler(self) -> None:
        while True:
            try:
                await self._tick()
            except Exception:
                log.exception("Ошибка планировщика календаря")
            await asyncio.sleep(SCHEDULER_INTERVAL)

    async def _tick(self) -> None:
        now = datetime.now(timezone.utc)
        for event in await self._db.calendar_pending():
            stage = due_stage(event, now)
            if stage is None or event.id is None:
                continue
            if stage == "announce_60":
                await self._publish(event, "a60", templates.calendar_announce(event, 60), ANNOUNCE_IMPACT)
                await self._db.set_calendar_flag(event.id, "announced_60")
            elif stage == "announce_5":
                await self._publish(event, "a5", templates.calendar_announce(event, 5), ANNOUNCE_IMPACT)
                await self._db.set_calendar_flag(event.id, "announced_5")
            elif stage == "result":
                verdict = compare_actual(event.actual, event.forecast)
                await self._publish(event, "res", templates.calendar_result(event, verdict), RESULT_IMPACT)
                await self._db.set_calendar_flag(event.id, "result_sent")
            elif stage == "expire":
                log.warning("FF-календарь: actual не появился за %d мин — %s", RESULT_TIMEOUT_MINUTES, event.title)
                await self._db.set_calendar_flag(event.id, "result_sent")

    async def _publish(self, event: CalendarEvent, stage: str, text: str, impact: int) -> None:
        """Синтетический news_item + score → штатная доставка sender'ом, минуя LLM."""
        now_iso = utc_now_iso()
        item = NewsItem(
            source_id=self._source_id,
            external_id=f"{event.external_key}#{stage}",
            url=None,
            title=text,
            content="",
            published_at=now_iso,
            collected_at=now_iso,
            content_hash=hashlib.sha256(f"{event.external_key}#{stage}".encode()).hexdigest(),
        )
        item_id = await self._db.insert_news_item(item)
        if item_id is None:
            return  # уже публиковали (защита UNIQUE)
        await self._db.save_score(
            Score(
                news_item_id=item_id,
                impact=impact,
                category="macro",
                sentiment="neutral",
                coins=[],
                summary_ru=text,
                detail_ru="",
                scored_by="keywords",
                scored_at=now_iso,
            )
        )
        log.info("Календарь: %s", text)
