"""M2 — Telegram-коллектор: Telethon на юзер-сессии, push новых сообщений в пайплайн."""
from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict

from telethon import TelegramClient, events, utils
from telethon.errors import FloodWaitError

from src.config import ChannelConfig, Config
from src.models import RawItem
from src.ops.health import HealthMonitor

log = logging.getLogger(__name__)

SESSION_DIR = "data"
TITLE_MAX_LEN = 200
KEEPALIVE_INTERVAL = 60
_SEEN_GROUPS_MAX = 256
_NUMERIC_ID = re.compile(r"-?\d+")


class InvalidSessionError(RuntimeError):
    """Сессия отсутствует/невалидна — фатально, нужен интерактивный create_session.py."""


class TgListener:
    def __init__(
        self,
        config: Config,
        queue: "asyncio.Queue[RawItem]",
        ops: HealthMonitor | None = None,
    ) -> None:
        self._config = config
        self._queue = queue
        self._ops = ops
        # peer_id -> (конфиг канала, username для t.me-ссылок)
        self._chats: dict[int, tuple[ChannelConfig, str | None]] = {}
        self._seen_groups: OrderedDict[int, None] = OrderedDict()  # альбомы: только первое сообщение

    async def run(self) -> None:
        if self._config.tg_api_id is None or self._config.tg_api_hash is None:
            raise RuntimeError("TgListener запущен без TG_API_ID/TG_API_HASH")
        session_path = f"{SESSION_DIR}/{self._config.tg_session}"
        client = TelegramClient(session_path, self._config.tg_api_id, self._config.tg_api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise InvalidSessionError(
                    f"Telethon-сессия {session_path}.session отсутствует или невалидна. "
                    "Запусти интерактивно: python scripts/create_session.py"
                )
            await self._resolve_channels(client)
            if not self._chats:
                log.error("Ни один Telegram-канал не доступен — TG-коллектор в простое")
                await asyncio.Event().wait()  # остальные коллекторы продолжают работать
            client.add_event_handler(self._on_new_message, events.NewMessage(chats=list(self._chats)))
            log.info("TG-коллектор слушает каналов: %d", len(self._chats))
            keepalive = asyncio.create_task(self._keepalive(client))
            try:
                await client.run_until_disconnected()
            finally:
                keepalive.cancel()
            log.error("Telethon отключился и не восстановился — TG-коллектор остановлен")
            await asyncio.Event().wait()
        finally:
            await client.disconnect()

    async def _keepalive(self, client: TelegramClient) -> None:
        """Heartbeat, пока соединение живо: TG — push-канал, тишина ночью нормальна."""
        while True:
            if self._ops is not None and client.is_connected():
                self._ops.beat("Telegram")
            await asyncio.sleep(KEEPALIVE_INTERVAL)

    async def _resolve_channels(self, client: TelegramClient) -> None:
        for channel in self._config.telegram_channels:
            identifier: str | int = channel.id
            if isinstance(identifier, str) and _NUMERIC_ID.fullmatch(identifier):
                identifier = int(identifier)
            try:
                try:
                    entity = await client.get_entity(identifier)
                except FloodWaitError as exc:
                    log.warning("FloodWait %dс при резолве %s", exc.seconds, channel.title)
                    await asyncio.sleep(exc.seconds + 5)
                    entity = await client.get_entity(identifier)
            except Exception as exc:  # kicked / не подписан / не существует — остальные работают
                log.error("Канал %s (%s) недоступен: %s — пропускаю", channel.title, channel.id, exc)
                continue
            self._chats[utils.get_peer_id(entity)] = (channel, getattr(entity, "username", None))

    async def _on_new_message(self, event: events.NewMessage.Event) -> None:
        try:
            await self._handle(event)
        except FloodWaitError as exc:
            log.warning("FloodWait: сон %d секунд", exc.seconds + 5)
            await asyncio.sleep(exc.seconds + 5)
        except Exception:
            log.exception("Ошибка обработки сообщения из %s", event.chat_id)

    async def _handle(self, event: events.NewMessage.Event) -> None:
        mapped = self._chats.get(event.chat_id)
        if mapped is None:
            return
        channel, username = mapped
        message = event.message
        text = (message.message or "").strip()
        if not text:
            return  # посты без текста (только медиа) — пропускаем
        if message.grouped_id is not None:
            if message.grouped_id in self._seen_groups:
                return  # альбом: берём только первое сообщение группы
            self._seen_groups[message.grouped_id] = None
            while len(self._seen_groups) > _SEEN_GROUPS_MAX:
                self._seen_groups.popitem(last=False)

        title = " ".join(text.split())[:TITLE_MAX_LEN]
        url = f"https://t.me/{username}/{message.id}" if username and not channel.private else None
        await self._queue.put(
            RawItem(
                source_type="telegram",
                source_identifier=str(channel.id),
                external_id=str(message.id),
                url=url,
                title=title,
                content=text,
                published_at=message.date,
            )
        )
