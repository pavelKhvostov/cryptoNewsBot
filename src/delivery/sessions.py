"""Торговые сессии: метка в новостях, анонсы открытия, утренний дайджест «Пока ты спал».

Все границы — по МСК. Отметки «уже отправлено сегодня» живут в service_state,
чтобы рестарт бота не дублировал анонсы.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot

from src.config import Config
from src.db import Database
from src.delivery import templates
from src.delivery.sender import build_news_message, in_quiet_hours
from src.models import iso_utc

log = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
TICK_SECONDS = 30
ANNOUNCE_WINDOW_MINUTES = 30  # опоздали больше чем на 30 мин (рестарт) — молча пропускаем
MORNING_DIGEST_HOUR = 8
MORNING_WINDOW_HOURS = 9  # 23:00 вчера — 08:00 сегодня
MORNING_LIMIT = 5
PAUSE_BETWEEN_SENDS = 0.4


@dataclass(frozen=True)
class Session:
    key: str
    open_hour: int
    open_minute: int
    close_hour: int
    close_minute: int


SESSIONS: tuple[Session, ...] = (
    Session("asia", 3, 0, 11, 0),
    Session("europe", 10, 0, 18, 30),
    Session("us", 16, 30, 23, 0),
)


def label_key_for(hour: int, minute: int) -> str:
    """Какая сессия «главная» в этот момент МСК (пересечения отданы младшей сессии)."""
    minutes = hour * 60 + minute
    if 3 * 60 <= minutes < 10 * 60:
        return "asia"
    if 10 * 60 <= minutes < 16 * 60 + 30:
        return "europe"
    if 16 * 60 + 30 <= minutes < 23 * 60:
        return "us"
    return "offhours"


def announcement_action(now_msk: datetime, open_hour: int, open_minute: int) -> str | None:
    """'send' — пора отправлять; 'mark' — время прошло (рестарт), отметить молча; None — рано."""
    opening = now_msk.replace(hour=open_hour, minute=open_minute, second=0, microsecond=0)
    minutes = (now_msk - opening).total_seconds() / 60
    if minutes < 0:
        return None
    return "send" if minutes <= ANNOUNCE_WINDOW_MINUTES else "mark"


class SessionScheduler:
    """Раз в 30с: анонсы открытия сессий и утренний дайджест, по разу в день."""

    def __init__(self, bot: Bot, db: Database, config: Config) -> None:
        self._bot = bot
        self._db = db
        self._config = config

    async def run(self) -> None:
        while True:
            try:
                await self._tick()
            except Exception:
                log.exception("Ошибка планировщика сессий")
            await asyncio.sleep(TICK_SECONDS)

    async def _tick(self) -> None:
        now_msk = datetime.now(MSK)
        today = now_msk.strftime("%Y-%m-%d")
        for session in SESSIONS:
            state_key = f"session:{session.key}"
            if await self._db.get_state(state_key) == today:
                continue
            action = announcement_action(now_msk, session.open_hour, session.open_minute)
            if action is None:
                continue
            await self._db.set_state(state_key, today)
            if action == "send":
                await self._announce_session(session, now_msk)

        if await self._db.get_state("morning_digest") != today:
            action = announcement_action(now_msk, MORNING_DIGEST_HOUR, 0)
            if action is not None:
                await self._db.set_state("morning_digest", today)
                if action == "send":
                    await self._send_morning_digest()

    async def _announce_session(self, session: Session, now_msk: datetime) -> None:
        window_start = now_msk.replace(
            hour=session.open_hour, minute=session.open_minute, second=0, microsecond=0
        )
        window_end = now_msk.replace(
            hour=session.close_hour, minute=session.close_minute, second=0, microsecond=0
        )
        events = await self._db.calendar_events_between(
            iso_utc(window_start.astimezone(timezone.utc)),
            iso_utc(window_end.astimezone(timezone.utc)),
        )
        text = templates.session_open_message(session.key, events)
        await self._broadcast(text, now_msk.hour)
        log.info("Анонс сессии %s отправлен (%d макро-событий)", session.key, len(events))

    async def _send_morning_digest(self) -> None:
        candidates = await self._db.digest_24h(window_hours=MORNING_WINDOW_HOURS)
        now_hour = datetime.now(MSK).hour
        for subscriber in await self._db.get_active_subscribers():
            if in_quiet_hours(subscriber.quiet_hours, now_hour):
                continue
            selected = [
                candidate
                for candidate in candidates
                if candidate.score.impact >= subscriber.min_impact
                and candidate.score.category not in subscriber.muted_categories
            ][:MORNING_LIMIT]
            try:
                if not selected:
                    await self._bot.send_message(
                        subscriber.chat_id,
                        templates.MORNING_CALM.format(threshold=subscriber.min_impact),
                    )
                    continue
                await self._bot.send_message(
                    subscriber.chat_id, templates.MORNING_HEADER.format(count=len(selected))
                )
                for candidate in selected:
                    text, preview = build_news_message(candidate, self._config.scoring.urgent_impact)
                    await self._bot.send_message(
                        subscriber.chat_id, text, link_preview_options=preview
                    )
                    await asyncio.sleep(PAUSE_BETWEEN_SENDS)
            except Exception as exc:  # один подписчик не ломает рассылку
                log.warning("Утренний дайджест не доставлен %d: %s", subscriber.chat_id, exc)
        log.info("Утренний дайджест отправлен")

    async def _broadcast(self, text: str, msk_hour: int) -> None:
        for subscriber in await self._db.get_active_subscribers():
            if in_quiet_hours(subscriber.quiet_hours, msk_hour):
                continue
            try:
                await self._bot.send_message(subscriber.chat_id, text)
            except Exception as exc:
                log.warning("Анонс сессии не доставлен %d: %s", subscriber.chat_id, exc)
            await asyncio.sleep(PAUSE_BETWEEN_SENDS)
