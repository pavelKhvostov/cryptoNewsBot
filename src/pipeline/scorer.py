"""M7 — скоринг. Фаза 1: взвешенные ключевые слова; Фаза 2: Groq LLM с фолбэком на keywords.

По решению владельца JSON LLM расширен полем detail_ru — подробный пересказ
новости по-русски для чтения без перехода по ссылке.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from groq import AsyncGroq

from src.config import KEYWORD_RULES, Config
from src.models import CATEGORIES, SENTIMENTS, NewsItem, Score, iso_utc

log = logging.getLogger(__name__)

NO_MATCH_IMPACT = 2
NO_MATCH_CATEGORY = "other"
OPINION_IMPACT_CAP = 7  # сигнальные (trust=opinion) каналы не могут генерить 🚨
SUMMARY_MAX_LEN = 250
DETAIL_FALLBACK_MAX_LEN = 800
LLM_MAX_REQUESTS_PER_MINUTE = 25
LLM_CONTENT_LIMIT = 1500

SYSTEM_PROMPT = """Ты — аналитик крипторынка. Оцени новость и верни СТРОГО JSON без пояснений:
{"impact": <0-10>, "category": "<macro|regulation|hack|whale|listing|etf_institutional|market|other>",
 "sentiment": "<bullish|bearish|neutral>", "coins": ["<тикеры>"], "summary_ru": "<1-2 предложения по-русски>",
 "detail_ru": "<подробный пересказ новости по-русски, 2-5 предложений: все ключевые факты, цифры и имена>",
 "market_ru": "<влияние на крипторынок по-русски, 1-2 предложения: на какие монеты и как может повлиять>"}
Шкала impact: 0-3 шум/реклама/мнение без фактов; 4-5 заметно для отдельных монет;
6-7 значимо для рынка (регуляция, листинги, крупные партнёрства);
8 макро-данные и решения ФРС; 9-10 срочное: взломы, банкротства, запреты, форс-мажор.
Рекламные и реферальные посты, розыгрыши, «сигналы» без новости — всегда impact 0-2.
summary_ru, detail_ru и market_ru — факты, без воды, без эмодзи."""


def keyword_score(text: str) -> tuple[int, str]:
    """Максимальный impact из совпавших правил; ничего не совпало → (2, 'other')."""
    best_impact = -1
    best_category = NO_MATCH_CATEGORY
    for pattern, impact, category in KEYWORD_RULES:
        if impact > best_impact and pattern.search(text):
            best_impact, best_category = impact, category
    if best_impact < 0:
        return NO_MATCH_IMPACT, NO_MATCH_CATEGORY
    return best_impact, best_category


def score_item(item: NewsItem, source_trust: str) -> Score:
    """Keyword-скоринг (Фаза 1 и фолбэк Фазы 2)."""
    if item.id is None:
        raise ValueError("NewsItem без id: сначала insert_news_item")
    impact, category = keyword_score(f"{item.title}\n{item.content}")
    if source_trust == "opinion":
        impact = min(impact, OPINION_IMPACT_CAP)
    detail = item.content.strip()[:DETAIL_FALLBACK_MAX_LEN]
    if detail == item.title.strip():
        detail = ""
    return Score(
        news_item_id=item.id,
        impact=impact,
        category=category,
        sentiment="neutral",
        coins=[],
        summary_ru=item.title[:SUMMARY_MAX_LEN],
        detail_ru=detail,
        scored_by="keywords",
        scored_at=iso_utc(datetime.now(timezone.utc)),
    )


def parse_llm_response(text: str) -> dict[str, Any] | None:
    """Валидация JSON от LLM: типы и допустимые значения; невалидно → None (ретрай/фолбэк)."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None

    impact = data.get("impact")
    if isinstance(impact, float) and impact.is_integer():
        impact = int(impact)
    if not isinstance(impact, int) or isinstance(impact, bool) or not 0 <= impact <= 10:
        return None

    category = data.get("category")
    if category not in CATEGORIES:
        return None
    sentiment = data.get("sentiment")
    if sentiment not in SENTIMENTS:
        return None

    coins_raw = data.get("coins", [])
    if not isinstance(coins_raw, list):
        return None
    coins = [c.strip().lstrip("$").upper() for c in coins_raw if isinstance(c, str) and c.strip()][:6]

    summary_ru = data.get("summary_ru")
    if not isinstance(summary_ru, str) or not summary_ru.strip():
        return None
    detail_ru = data.get("detail_ru", "")
    if not isinstance(detail_ru, str):
        detail_ru = ""
    market_ru = data.get("market_ru", "")
    if not isinstance(market_ru, str):
        market_ru = ""

    return {
        "impact": impact,
        "category": category,
        "sentiment": sentiment,
        "coins": coins,
        "summary_ru": summary_ru.strip(),
        "detail_ru": detail_ru.strip(),
        "market_ru": market_ru.strip(),
    }


class _RateLimiter:
    """Скользящее окно: не более max_per_minute запросов за 60 секунд."""

    def __init__(self, max_per_minute: int) -> None:
        self._max = max_per_minute
        self._times: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._times and self._times[0] <= now - 60:
                    self._times.popleft()
                if len(self._times) < self._max:
                    self._times.append(now)
                    return
                wait = self._times[0] + 60 - now
            await asyncio.sleep(max(wait, 0.1))


class LlmScorer:
    """Groq chat.completions: один запрос на новость, ретраи 1с/2с/4с, None = фолбэк."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._client = AsyncGroq(
            api_key=config.groq_api_key,
            timeout=config.llm.timeout_seconds,
            max_retries=0,  # ретраи делаем сами по спецификации
        )
        self._limiter = _RateLimiter(LLM_MAX_REQUESTS_PER_MINUTE)

    async def score(self, item: NewsItem, source_title: str, trust: str) -> dict[str, Any] | None:
        for attempt in range(self._config.llm.max_retries):
            try:
                await self._limiter.acquire()
                text = await self._complete(item, source_title, trust)
                parsed = parse_llm_response(text)
                if parsed is not None:
                    return parsed
                log.warning("LLM вернул невалидный JSON (попытка %d): %.120s", attempt + 1, text)
            except Exception as exc:  # 429/5xx/timeout — не роняем пайплайн
                log.warning("Ошибка Groq (попытка %d): %s", attempt + 1, exc)
            if attempt < self._config.llm.max_retries - 1:
                await asyncio.sleep(2**attempt)
        return None

    async def _complete(self, item: NewsItem, source_title: str, trust: str) -> str:
        user_message = (
            f"Источник: {source_title} ({trust})\n"
            f"Заголовок: {item.title}\n"
            f"Текст: {item.content[:LLM_CONTENT_LIMIT]}"
        )
        response = await self._client.chat.completions.create(
            model=self._config.llm.model,
            temperature=self._config.llm.temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
        )
        return response.choices[0].message.content or ""


class Scorer:
    """Фасад: LLM при наличии GROQ_API_KEY, иначе (или при отказе LLM) — keywords."""

    def __init__(self, config: Config) -> None:
        self._llm: LlmScorer | None = LlmScorer(config) if config.groq_api_key else None

    @property
    def llm_available(self) -> bool:
        return self._llm is not None

    async def try_llm(self, item: NewsItem, source_title: str, trust: str) -> Score | None:
        """LLM-оценка без фолбэка; None — LLM выключен или не ответил валидно."""
        if item.id is None:
            raise ValueError("NewsItem без id: сначала insert_news_item")
        if self._llm is None:
            return None
        parsed = await self._llm.score(item, source_title, trust)
        if parsed is None:
            return None
        impact = parsed["impact"]
        if trust == "opinion":
            impact = min(impact, OPINION_IMPACT_CAP)
        return Score(
            news_item_id=item.id,
            impact=impact,
            category=parsed["category"],
            sentiment=parsed["sentiment"],
            coins=parsed["coins"],
            summary_ru=parsed["summary_ru"],
            detail_ru=parsed["detail_ru"],
            market_ru=parsed["market_ru"],
            scored_by="llm",
            scored_at=iso_utc(datetime.now(timezone.utc)),
        )

    async def score(self, item: NewsItem, source_title: str, trust: str) -> Score:
        result = await self.try_llm(item, source_title, trust)
        if result is not None:
            return result
        if self._llm is not None:
            log.warning("LLM недоступен для #%d — keyword-фолбэк", item.id)
        return score_item(item, trust)
