"""M9 — health-мониторинг (Фаза 4): heartbeat коллекторов + алерты владельцу.

Коллектор без успешной итерации дольше своего таймаута → однократный алерт
владельцу в личку, повтор не чаще раза в час на коллектор.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from aiogram import Bot

from src.delivery import templates

log = logging.getLogger(__name__)

CHECK_INTERVAL = 60
ALERT_REPEAT_SECONDS = 3600


class HealthMonitor:
    """beat() зовут коллекторы после успешной итерации; run() — фоновый таск проверки."""

    def __init__(
        self,
        bot: Bot | None,
        owner_chat_id: int | None,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bot = bot
        self._owner_chat_id = owner_chat_id
        self._time = time_fn
        self._timeouts: dict[str, float] = {}
        self._last_beat: dict[str, float] = {}
        self._last_alert: dict[str, float] = {}

    def register(self, name: str, timeout_seconds: float) -> None:
        self._timeouts[name] = timeout_seconds
        self._last_beat[name] = self._time()

    def beat(self, name: str) -> None:
        self._last_beat[name] = self._time()

    def _should_alert(self, key: str) -> bool:
        now = self._time()
        if now - self._last_alert.get(key, float("-inf")) < ALERT_REPEAT_SECONDS:
            return False
        self._last_alert[key] = now
        return True

    def check(self) -> list[str]:
        """Тексты алертов по молчащим коллекторам (с гейтом «раз в час»)."""
        now = self._time()
        alerts = []
        for name, timeout in self._timeouts.items():
            silent = now - self._last_beat[name]
            if silent > timeout and self._should_alert(f"health:{name}"):
                alerts.append(templates.HEALTH_ALERT.format(name=name, minutes=int(silent // 60)))
        return alerts

    async def alert(self, text: str, key: str) -> None:
        """Произвольный алерт от коллектора (например, фид падает 10 раз подряд)."""
        if self._should_alert(key):
            await self._send(text)

    async def run(self) -> None:
        while True:
            try:
                for text in self.check():
                    await self._send(text)
            except Exception:
                log.exception("Ошибка health-мониторинга")
            await asyncio.sleep(CHECK_INTERVAL)

    async def _send(self, text: str) -> None:
        log.warning("HEALTH: %s", text)
        if self._bot is None or self._owner_chat_id is None:
            return
        try:
            await self._bot.send_message(self._owner_chat_id, text)
        except Exception as exc:
            log.warning("Алерт владельцу не доставлен: %s", exc)
