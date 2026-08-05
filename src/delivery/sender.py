"""M8 — sender: фильтры per-подписчик, антифлуд, тихие часы, отправка (SPECIFICATION §9.2)."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import LinkPreviewOptions

from src.config import Config
from src.db import Database
from src.delivery import templates
from src.models import DeliveryCandidate, Subscriber, parse_iso

log = logging.getLogger(__name__)

MSK = ZoneInfo("Europe/Moscow")
POLL_SECONDS = 10
STALE_HOURS = 6  # скоренное, но никому не прошедшее за 6ч → filtered_out

_QUIET_RE = re.compile(r"^(\d{1,2})-(\d{1,2})$")


def build_news_message(
    candidate: DeliveryCandidate, urgent_impact: int
) -> tuple[str, LinkPreviewOptions]:
    """Текст сообщения + опции превью (картинка статьи НАД текстом, ссылок в тексте нет)."""
    from src.delivery.sessions import label_key_for  # локальный импорт: sessions использует sender

    published_msk = parse_iso(candidate.item.published_at).astimezone(MSK)
    time_msk = published_msk.strftime("%H:%M")
    session = templates.SESSION_LABELS[label_key_for(published_msk.hour, published_msk.minute)]
    text = templates.format_news(
        summary_ru=candidate.score.summary_ru,
        detail_ru=candidate.score.detail_ru,
        market_ru=candidate.score.market_ru,
        impact=candidate.score.impact,
        category=candidate.score.category,
        sentiment=candidate.score.sentiment,
        coins=candidate.score.coins,
        time_msk=time_msk,
        source_title=candidate.source_title,
        is_private=candidate.source_is_private,
        urgent_impact=urgent_impact,
        session_label=session,
    )
    if candidate.item.url and not candidate.source_is_private:
        preview = LinkPreviewOptions(
            is_disabled=False,
            url=candidate.item.url,
            prefer_large_media=True,
            show_above_text=True,
        )
    else:
        preview = LinkPreviewOptions(is_disabled=True)
    return text, preview


def in_quiet_hours(quiet_hours: str | None, msk_hour: int) -> bool:
    """Формат '23-08' по МСК; интервал может переходить через полночь."""
    if not quiet_hours:
        return False
    match = _QUIET_RE.match(quiet_hours)
    if not match:
        return False
    start, end = int(match.group(1)), int(match.group(2))
    if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
        return False
    if start < end:
        return start <= msk_hour < end
    return msk_hour >= start or msk_hour < end


def passes_filters(
    *,
    impact: int,
    category: str,
    subscriber: Subscriber,
    deliveries_last_hour: int,
    msk_hour: int,
    urgent_impact: int,
    max_posts_per_hour: int,
) -> bool:
    """Проверки по порядку §9.2: порог → категории → тихие часы → антифлуд (🚨 проходит всегда)."""
    if impact < subscriber.min_impact:
        return False
    if category in subscriber.muted_categories:
        return False
    if in_quiet_hours(subscriber.quiet_hours, msk_hour) and impact < urgent_impact:
        return False
    if deliveries_last_hour >= max_posts_per_hour and impact < urgent_impact:
        return False
    return True


class Sender:
    def __init__(self, bot: Bot, db: Database, config: Config) -> None:
        self._bot = bot
        self._db = db
        self._config = config

    async def run(self) -> None:
        while True:
            try:
                await self.process_once()
            except Exception:  # цикл доставки не должен падать
                log.exception("Ошибка цикла доставки")
            await asyncio.sleep(POLL_SECONDS)

    async def process_once(self) -> None:
        candidates = await self._db.get_scored_items()
        if candidates:
            subscribers = await self._db.get_active_subscribers()
            msk_hour = datetime.now(MSK).hour
            for candidate in candidates:
                if await self._deliver(candidate, subscribers, msk_hour):
                    await self._db.set_status(candidate.item.id, "delivered")
        await self._db.filter_out_stale(STALE_HOURS)

    async def _deliver(
        self, candidate: DeliveryCandidate, subscribers: list[Subscriber], msk_hour: int
    ) -> bool:
        scoring = self._config.scoring
        delivered_any = False
        for subscriber in subscribers:
            if await self._db.delivery_exists(candidate.item.id, subscriber.chat_id):
                delivered_any = True  # уже доставлено ранее (например, до рестарта)
                continue
            count_last_hour = await self._db.deliveries_last_hour(subscriber.chat_id)
            if not passes_filters(
                impact=candidate.score.impact,
                category=candidate.score.category,
                subscriber=subscriber,
                deliveries_last_hour=count_last_hour,
                msk_hour=msk_hour,
                urgent_impact=scoring.urgent_impact,
                max_posts_per_hour=scoring.max_posts_per_hour,
            ):
                continue
            message_id = await self._send(subscriber, candidate)
            if message_id is not None:
                await self._db.record_delivery(candidate.item.id, subscriber.chat_id, message_id)
                delivered_any = True
        return delivered_any

    async def _send(self, subscriber: Subscriber, candidate: DeliveryCandidate) -> int | None:
        """Отправка одному подписчику; None — не отправлено."""
        text, preview = build_news_message(candidate, self._config.scoring.urgent_impact)
        for attempt in range(2):
            try:
                message = await self._bot.send_message(
                    subscriber.chat_id, text, link_preview_options=preview
                )
                return message.message_id
            except TelegramRetryAfter as exc:
                if attempt == 1:
                    log.warning("RetryAfter повторно для %d — пропускаю", subscriber.chat_id)
                    return None
                await asyncio.sleep(exc.retry_after + 1)
            except TelegramForbiddenError:
                await self._db.set_subscriber_active(subscriber.chat_id, False)
                log.info("Подписчик %d заблокировал бота — отключён", subscriber.chat_id)
                return None
            except Exception as exc:
                log.warning("Не отправлено подписчику %d: %s", subscriber.chat_id, exc)
                return None
        return None
