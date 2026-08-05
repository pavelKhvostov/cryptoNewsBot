"""M8 — команды aiogram-бота (/start /stop /status /threshold /help)."""
from __future__ import annotations

import time

from aiogram import Dispatcher, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from src.config import Config
from src.db import Database
from src.delivery import templates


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
            )
        )

    @router.message(Command("stop"))
    async def cmd_stop(message: Message) -> None:
        await db.set_subscriber_active(message.chat.id, False)
        await message.answer(templates.STOPPED)

    @router.message(Command("status"))
    async def cmd_status(message: Message) -> None:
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
            )
        )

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

    @router.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        await message.answer(templates.HELP)

    @router.message()
    async def unknown(message: Message) -> None:
        await message.answer(templates.UNKNOWN)

    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher
