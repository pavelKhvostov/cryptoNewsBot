"""M8 — команды aiogram-бота: /start /stop /status /threshold /digest /categories /quiet
/help и команды владельца /sources /mute_source /unmute_source."""
from __future__ import annotations

import asyncio
import re
import time

from aiogram import Dispatcher, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from zoneinfo import ZoneInfo

from src.config import Config
from src.db import Database
from src.delivery import templates
from src.delivery.sender import build_news_message
from src.delivery.sessions import label_key_for
from src.models import CATEGORIES, DeliveryCandidate, parse_iso

_QUIET_ARG = re.compile(r"^(\d{1,2})-(\d{1,2})$")
_MSK = ZoneInfo("Europe/Moscow")

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=templates.BUTTON_DIGEST)],
        [KeyboardButton(text=templates.BUTTON_SESSIONS), KeyboardButton(text=templates.BUTTON_STATUS)],
    ],
    resize_keyboard=True,
    is_persistent=True,
)


def categories_keyboard(muted: list[str]) -> InlineKeyboardMarkup:
    """8 категорий с toggle mute, по две в ряд: ✅ включена / 🔇 замьючена."""
    buttons = [
        InlineKeyboardButton(
            text=f"{'🔇' if category in muted else '✅'} {templates.CATEGORY_LABEL[category]}",
            callback_data=f"cat:{category}",
        )
        for category in CATEGORIES
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def create_dispatcher(db: Database, config: Config, started_at: float) -> Dispatcher:
    """started_at — time.monotonic() старта процесса, для аптайма в /status."""
    router = Router()

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        user = message.from_user
        is_owner = config.owner_chat_id is not None and message.chat.id == config.owner_chat_id
        await db.upsert_subscriber(
            chat_id=message.chat.id,
            username=user.username if user else None,
            first_name=user.first_name if user else None,
            is_owner=is_owner,
            default_min_impact=config.scoring.min_impact_default,
        )
        subscriber = await db.get_subscriber(message.chat.id)
        assert subscriber is not None
        await message.answer(
            templates.WELCOME.format(
                threshold=subscriber.min_impact,
                categories=templates.categories_label(subscriber.muted_categories),
            ),
            reply_markup=MAIN_KEYBOARD,
        )

    @router.message(Command("stop"))
    async def cmd_stop(message: Message) -> None:
        await db.set_subscriber_active(message.chat.id, False)
        await message.answer(templates.STOPPED)

    async def send_status(message: Message) -> None:
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        collected, unique, delivered = await db.stats_24h(message.chat.id)
        await message.answer(
            templates.STATUS.format(
                collected=collected,
                unique=unique,
                delivered=delivered,
                threshold=subscriber.min_impact,
                categories=templates.categories_label(subscriber.muted_categories),
                uptime=templates.format_uptime(time.monotonic() - started_at),
            ),
            reply_markup=MAIN_KEYBOARD,
        )

    async def send_digest(message: Message) -> None:
        """Топ за 24 часа: каждая новость отдельным сообщением с картинкой-превью."""
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        selected = [
            candidate
            for candidate in await db.digest_24h()
            if candidate.score.impact >= subscriber.min_impact
            and candidate.score.category not in subscriber.muted_categories
        ][: templates.DIGEST_LIMIT]
        if not selected:
            await message.answer(
                templates.DIGEST_EMPTY.format(threshold=subscriber.min_impact),
                reply_markup=MAIN_KEYBOARD,
            )
            return
        await message.answer(
            templates.DIGEST_HEADER.format(count=len(selected), threshold=subscriber.min_impact),
            reply_markup=MAIN_KEYBOARD,
        )
        for candidate in selected:
            text, preview = build_news_message(candidate, config.scoring.urgent_impact)
            try:
                await message.answer(text, link_preview_options=preview)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
                await message.answer(text, link_preview_options=preview)
            await asyncio.sleep(0.5)  # бережём лимиты Telegram при пачке сообщений

    async def send_sessions(message: Message) -> None:
        """Сводка за 24ч по торговым сессиям (одним сообщением)."""
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        buckets: dict[str, list[DeliveryCandidate]] = {}
        for candidate in await db.digest_24h(limit=300):
            published_msk = parse_iso(candidate.item.published_at).astimezone(_MSK)
            key = label_key_for(published_msk.hour, published_msk.minute)
            buckets.setdefault(key, []).append(candidate)
        await message.answer(
            templates.sessions_summary(buckets, subscriber.min_impact), reply_markup=MAIN_KEYBOARD
        )

    @router.message(Command("status"))
    async def cmd_status(message: Message) -> None:
        await send_status(message)

    @router.message(Command("digest"))
    async def cmd_digest(message: Message) -> None:
        await send_digest(message)

    @router.message(Command("sessions"))
    async def cmd_sessions(message: Message) -> None:
        await send_sessions(message)

    @router.message(F.text == templates.BUTTON_STATUS)
    async def button_status(message: Message) -> None:
        await send_status(message)

    @router.message(F.text == templates.BUTTON_DIGEST)
    async def button_digest(message: Message) -> None:
        await send_digest(message)

    @router.message(F.text == templates.BUTTON_SESSIONS)
    async def button_sessions(message: Message) -> None:
        await send_sessions(message)

    @router.message(Command("threshold"))
    async def cmd_threshold(message: Message, command: CommandObject) -> None:
        argument = (command.args or "").strip()
        if not argument.isdigit() or not 1 <= int(argument) <= 10:
            await message.answer(templates.THRESHOLD_INVALID)
            return
        updated = await db.set_min_impact(message.chat.id, int(argument))
        if not updated:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        await message.answer(templates.THRESHOLD_SET.format(threshold=int(argument)))

    @router.message(Command("categories"))
    async def cmd_categories(message: Message) -> None:
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        await message.answer(
            templates.CATEGORIES_PROMPT,
            reply_markup=categories_keyboard(subscriber.muted_categories),
        )

    @router.callback_query(F.data.startswith("cat:"))
    async def on_category_toggle(callback: CallbackQuery) -> None:
        if callback.message is None or callback.data is None:
            return
        subscriber = await db.get_subscriber(callback.message.chat.id)
        if subscriber is None:
            await callback.answer(templates.NOT_SUBSCRIBED)
            return
        category = callback.data.removeprefix("cat:")
        if category not in CATEGORIES:
            await callback.answer()
            return
        muted = list(subscriber.muted_categories)
        if category in muted:
            muted.remove(category)
        else:
            muted.append(category)
        await db.set_muted_categories(callback.message.chat.id, muted)
        await callback.message.edit_reply_markup(reply_markup=categories_keyboard(muted))
        await callback.answer()

    @router.message(Command("quiet"))
    async def cmd_quiet(message: Message, command: CommandObject) -> None:
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None:
            await message.answer(templates.NOT_SUBSCRIBED)
            return
        argument = (command.args or "").strip().lower()
        if argument == "off":
            await db.set_quiet_hours(message.chat.id, None)
            await message.answer(templates.QUIET_OFF)
            return
        match = _QUIET_ARG.match(argument)
        if not match:
            await message.answer(templates.QUIET_INVALID)
            return
        start, end = int(match.group(1)), int(match.group(2))
        if not (0 <= start <= 23 and 0 <= end <= 23) or start == end:
            await message.answer(templates.QUIET_INVALID)
            return
        await db.set_quiet_hours(message.chat.id, f"{start:02d}-{end:02d}")
        await message.answer(templates.QUIET_SET.format(start=f"{start:02d}", end=f"{end:02d}"))

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        await message.answer(templates.HELP)

    async def _require_owner(message: Message) -> bool:
        subscriber = await db.get_subscriber(message.chat.id)
        if subscriber is None or not subscriber.is_owner:
            await message.answer(templates.OWNER_ONLY)
            return False
        return True

    @router.message(Command("sources"))
    async def cmd_sources(message: Message) -> None:
        if not await _require_owner(message):
            return
        await message.answer(templates.sources_list(await db.list_sources_with_counts()))

    @router.message(Command("mute_source", "unmute_source"))
    async def cmd_toggle_source(message: Message, command: CommandObject) -> None:
        if not await _require_owner(message):
            return
        argument = (command.args or "").strip()
        if not argument.isdigit():
            await message.answer(templates.SOURCE_NOT_FOUND)
            return
        source_id = int(argument)
        enable = command.command == "unmute_source"
        if not await db.set_source_enabled(source_id, enable):
            await message.answer(templates.SOURCE_NOT_FOUND)
            return
        template = templates.SOURCE_UNMUTED if enable else templates.SOURCE_MUTED
        await message.answer(template.format(id=source_id))

    @router.message()
    async def unknown(message: Message) -> None:
        await message.answer(templates.UNKNOWN)

    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher
