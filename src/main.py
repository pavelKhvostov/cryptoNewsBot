"""Entrypoint: конфиг → БД → asyncio-таски (коллекторы, пайплайн, sender, бот)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import NamedTuple

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from src.collectors.cryptopanic import SOURCE_IDENTIFIER as CRYPTOPANIC_ID
from src.collectors.cryptopanic import CryptopanicPoller
from src.collectors.ff_calendar import FfCalendar
from src.collectors.rss_poller import RssPoller
from src.collectors.tg_listener import TgListener
from src.config import Config, ConfigError
from src.db import Database
from src.delivery import templates
from src.delivery.bot import create_dispatcher
from src.delivery.sender import Sender
from src.delivery.sessions import SessionScheduler
from src.ops.health import HealthMonitor
from src.models import RawItem
from src.pipeline import dedup
from src.pipeline.normalizer import normalize
from src.pipeline.scorer import Scorer

log = logging.getLogger(__name__)

DB_PATH = "data/sentinel.db"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


class SourceInfo(NamedTuple):
    id: int
    title: str
    trust: str
    is_private: bool


SourceMap = dict[tuple[str, str], SourceInfo]


def setup_logging() -> None:
    """stdout + ротация data/sentinel.log (10 МБ × 5), уровень из LOG_LEVEL."""
    Path("data").mkdir(exist_ok=True)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format=LOG_FORMAT,
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(
                "data/sentinel.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
            ),
        ],
    )


async def register_sources(db: Database, config: Config) -> SourceMap:
    mapping: SourceMap = {}
    if config.telegram_enabled:
        for channel in config.telegram_channels:
            source_id = await db.upsert_source(
                "telegram", str(channel.id), channel.title, channel.trust, channel.private
            )
            mapping[("telegram", str(channel.id))] = SourceInfo(
                source_id, channel.title, channel.trust, channel.private
            )
    for feed in config.rss_feeds:
        source_id = await db.upsert_source("rss", feed.url, feed.title)
        mapping[("rss", feed.url)] = SourceInfo(source_id, feed.title, "news", False)
    if config.cryptopanic_token:
        source_id = await db.upsert_source("cryptopanic", CRYPTOPANIC_ID, "CryptoPanic")
        mapping[("cryptopanic", CRYPTOPANIC_ID)] = SourceInfo(source_id, "CryptoPanic", "news", False)
    return mapping


async def process_raw_item(
    raw: RawItem, db: Database, config: Config, sources: SourceMap, scorer: Scorer
) -> None:
    """Нормализация → вставка → дедуп (хэш + fuzzy) → скоринг (LLM/keywords)."""
    info = sources.get((raw.source_type, raw.source_identifier))
    if info is None:
        log.warning("Неизвестный источник: %s %s", raw.source_type, raw.source_identifier)
        return
    if not await db.source_enabled(info.id):
        return  # источник выключен владельцем (/mute_source)
    item = normalize(raw, info.id)
    item_id = await db.insert_news_item(item)
    if item_id is None:
        return  # уже видели этот external_id — UNIQUE(source_id, external_id)
    item.id = item_id
    duplicate_of = await dedup.check_duplicate(
        db, item, config.dedup.window_hours, fuzzy_threshold=config.dedup.fuzzy_threshold
    )
    if duplicate_of is not None:
        return  # дубликаты не скорятся и не доставляются
    await db.save_score(await scorer.score(item, info.title, info.trust))


async def pipeline_worker(
    queue: "asyncio.Queue[RawItem]", db: Database, config: Config, sources: SourceMap, scorer: Scorer
) -> None:
    while True:
        raw = await queue.get()
        try:
            await process_raw_item(raw, db, config, sources, scorer)
        except Exception:  # один битый элемент не роняет пайплайн
            log.exception("Ошибка пайплайна: %.80s", raw.title)
        finally:
            queue.task_done()


RESCORE_BATCH = 8
RESCORE_MAX_ATTEMPTS = 2
RESCORE_IDLE_SECONDS = 60


async def rescore_batch(db: Database, scorer: Scorer, attempts: dict[int, int]) -> int:
    """Одна пачка апгрейда keyword-оценок до LLM; вернуть число обработанных."""
    batch = [
        (item, title, trust)
        for item, title, trust in await db.keyword_scored_recent(limit=RESCORE_BATCH * 3)
        if attempts.get(item.id or 0, 0) < RESCORE_MAX_ATTEMPTS
    ][:RESCORE_BATCH]
    for item, source_title, trust in batch:
        score = await scorer.try_llm(item, source_title, trust)
        if score is not None:
            await db.save_score(score)
        else:
            attempts[item.id or 0] = attempts.get(item.id or 0, 0) + 1
    return len(batch)


async def rescore_worker(db: Database, scorer: Scorer) -> None:
    """Фоновый апгрейд: новости, оценённые keywords (бэклог/фолбэк), переоцениваются LLM."""
    attempts: dict[int, int] = {}
    while True:
        try:
            processed = await rescore_batch(db, scorer, attempts)
        except Exception:
            log.exception("Ошибка пере-оценки")
            processed = 0
        if processed:
            log.info("Пере-оценка LLM: обработано %d", processed)
            await asyncio.sleep(5)
        else:
            await asyncio.sleep(RESCORE_IDLE_SECONDS)


async def run() -> None:
    config = Config.load()
    if config.groq_api_key is None:
        log.warning("GROQ_API_KEY не задан — скоринг в режиме keywords-only")

    db = Database()
    await db.connect(DB_PATH)
    sources = await register_sources(db, config)
    scorer = Scorer(config)
    queue: "asyncio.Queue[RawItem]" = asyncio.Queue()

    bot = Bot(
        config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    dispatcher = create_dispatcher(db, config, started_at=time.monotonic())

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    ff_source_id = await db.upsert_source("ff_calendar", "ff", "ForexFactory")
    monitor = HealthMonitor(bot, config.owner_chat_id)
    calendar = FfCalendar(config, db, ff_source_id, ops=monitor)

    monitor.register("RSS", timeout_seconds=600)  # спецификация: молчание >10 мин — алерт
    monitor.register("FF-календарь", timeout_seconds=config.intervals.ff_calendar_seconds * 2 + 300)

    tasks = [
        asyncio.create_task(RssPoller(config, queue, ops=monitor).run(), name="rss_poller"),
        asyncio.create_task(pipeline_worker(queue, db, config, sources, scorer), name="pipeline"),
        asyncio.create_task(Sender(bot, db, config).run(), name="sender"),
        asyncio.create_task(dispatcher.start_polling(bot, handle_signals=False), name="bot"),
        asyncio.create_task(calendar.run_poller(), name="ff_poller"),
        asyncio.create_task(calendar.run_scheduler(), name="ff_scheduler"),
        asyncio.create_task(monitor.run(), name="health"),
    ]
    if config.telegram_enabled:
        monitor.register("Telegram", timeout_seconds=600)
        tasks.append(asyncio.create_task(TgListener(config, queue, ops=monitor).run(), name="tg_listener"))
    else:
        log.warning(
            "TG_API_ID/TG_API_HASH не заполнены — Telegram-каналы отключены, работаю только на RSS"
        )
    if config.cryptopanic_token:
        monitor.register("CryptoPanic", timeout_seconds=config.intervals.cryptopanic_seconds * 4 + 300)
        tasks.append(
            asyncio.create_task(CryptopanicPoller(config, queue, ops=monitor).run(), name="cryptopanic")
        )
    else:
        log.info("CRYPTOPANIC_TOKEN не задан — коллектор CryptoPanic выключен")
    if scorer.llm_available:
        tasks.append(asyncio.create_task(rescore_worker(db, scorer), name="rescore"))
    tasks.append(asyncio.create_task(SessionScheduler(bot, db, config).run(), name="sessions"))
    stop_task = asyncio.create_task(stop.wait(), name="stop")
    log.info("CryptoNews Sentinel запущен")

    if config.owner_chat_id is not None:
        try:
            await bot.send_message(config.owner_chat_id, templates.STARTUP_ALERT)
        except Exception as exc:  # владелец мог не нажать /start — не критично
            log.info("Стартовый алерт не доставлен: %s", exc)

    try:
        done, _ = await asyncio.wait([*tasks, stop_task], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stop_task and task.exception() is not None:
                raise task.exception()  # type: ignore[misc]
        log.info("Получен сигнал остановки, завершаюсь")
    finally:
        # graceful shutdown: гасим коллекторов, даём пайплайну дописать очередь, закрываем всё
        pipeline_task = next(task for task in tasks if task.get_name() == "pipeline")
        for task in (*tasks, stop_task):
            if task is not pipeline_task:
                task.cancel()
        with contextlib.suppress(asyncio.TimeoutError, TimeoutError):
            await asyncio.wait_for(queue.join(), timeout=5)
        pipeline_task.cancel()
        await asyncio.gather(*tasks, stop_task, return_exceptions=True)
        await bot.session.close()
        await db.close()


def main() -> None:
    setup_logging()
    try:
        asyncio.run(run())
    except ConfigError as exc:
        log.critical("Ошибка конфигурации: %s", exc)
        raise SystemExit(1) from None
    except Exception as exc:
        log.critical("Фатальная ошибка: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
