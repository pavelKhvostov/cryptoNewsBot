"""Все пользовательские строки бота — только здесь, только русский."""
from __future__ import annotations

import html

CATEGORY_EMOJI: dict[str, str] = {
    "macro": "🏦",
    "regulation": "⚖️",
    "hack": "🔓",
    "whale": "🐋",
    "listing": "📥",
    "etf_institutional": "🏛️",
    "market": "📊",
    "other": "📰",
}
SENTIMENT_MARK: dict[str, str] = {"bullish": "▲", "bearish": "▼", "neutral": "◆"}
PRIVATE_SOURCE = "по данным закрытого канала"
TG_MESSAGE_LIMIT = 4096
CATEGORIES_ALL = "все"

HELP = (
    "Команды:\n"
    "/start — включить рассылку\n"
    "/stop — остановить рассылку\n"
    "/status — статистика за 24 часа\n"
    "/threshold N — порог важности от 1 до 10, например /threshold 7\n"
    "/help — эта справка"
)

WELCOME = (
    "Привет! Я CryptoNews Sentinel — присылаю только рыночно значимые крипто-новости "
    "с оценкой важности (impact 0–10).\n\n"
    "Твои настройки:\n"
    "• порог важности: {threshold} (приходят новости с impact ≥ {threshold})\n"
    "• категории: {categories}\n\n" + HELP
)

STOPPED = "Рассылка остановлена. /start — включить обратно."

STATUS = (
    "За 24ч: собрано {collected}, уникальных {unique}, доставлено тебе {delivered}. "
    "Порог: {threshold}. Категории: {categories}. Аптайм: {uptime}."
)

THRESHOLD_SET = "Порог важности: {threshold}. Будут приходить новости с impact ≥ {threshold}."
THRESHOLD_INVALID = "Укажи число от 1 до 10, например: /threshold 7"

NOT_SUBSCRIBED = "Ты ещё не подписан. Жми /start."

UNKNOWN = "Не понял. /help — список команд."


def categories_label(muted: list[str]) -> str:
    return CATEGORIES_ALL if not muted else "все, кроме: " + ", ".join(muted)


def format_uptime(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days}д {hours}ч {mins}м"
    if hours:
        return f"{hours}ч {mins}м"
    return f"{mins}м"


def format_news(
    *,
    summary_ru: str,
    detail_ru: str = "",
    impact: int,
    category: str,
    sentiment: str,
    coins: list[str],
    time_msk: str,
    source_title: str,
    url: str | None,
    is_private: bool,
    urgent_impact: int,
) -> str:
    """Сообщение подписчику (HTML parse_mode): формат §9.2 + разворачиваемый пересказ.

    summary_ru не усекается; при нехватке места до лимита Telegram (4096)
    усекается только detail_ru.
    """
    prefix = "🚨 " if impact >= urgent_impact else ""
    emoji = CATEGORY_EMOJI.get(category, CATEGORY_EMOJI["other"])
    head = f"{prefix}{emoji} <b>{html.escape(summary_ru)}</b>"

    meta = f"{SENTIMENT_MARK.get(sentiment, SENTIMENT_MARK['neutral'])} · impact {impact}/10"
    if coins:
        meta += " · " + ", ".join(coins)

    if is_private:
        source = PRIVATE_SOURCE
    elif url:
        source = f'<a href="{html.escape(url, quote=True)}">{html.escape(source_title)}</a>'
    else:
        source = html.escape(source_title)

    tail = f"{meta}\n{time_msk} · {source}"

    detail = detail_ru.strip()
    if detail and detail != summary_ru.strip():
        # бюджет на цитату: лимит минус остальной текст, теги и переносы
        budget = TG_MESSAGE_LIMIT - len(head) - len(tail) - len("<blockquote expandable></blockquote>") - 4
        escaped = html.escape(detail)
        if len(escaped) > budget:
            escaped = escaped[: max(budget - 1, 0)] + "…"
        if budget > 50:
            return f"{head}\n\n<blockquote expandable>{escaped}</blockquote>\n{tail}"

    text = f"{head}\n\n{tail}"
    if len(text) > TG_MESSAGE_LIMIT:
        text = text[: TG_MESSAGE_LIMIT - 1] + "…"
    return text
