"""Все пользовательские строки бота — только здесь, только русский."""
from __future__ import annotations

import html
from zoneinfo import ZoneInfo

from src.models import CalendarEvent, parse_iso

_MSK = ZoneInfo("Europe/Moscow")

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

CATEGORY_LABEL: dict[str, str] = {
    "macro": "Макро",
    "regulation": "Регуляция",
    "hack": "Взломы",
    "whale": "Киты",
    "listing": "Листинги",
    "etf_institutional": "ETF/институционалы",
    "market": "Рынок",
    "other": "Прочее",
}

HELP = (
    "Команды:\n"
    "/start — включить рассылку\n"
    "/stop — остановить рассылку\n"
    "/status — статистика за 24 часа\n"
    "/threshold N — порог важности от 1 до 10, например /threshold 7\n"
    "/digest — топ новостей за последние сутки\n"
    "/categories — включить/замьютить категории\n"
    "/quiet 23-08 — тихие часы по МСК (🚨 приходят всегда), /quiet off — сброс\n"
    "/help — эта справка"
)

CATEGORIES_PROMPT = "Категории новостей: ✅ — включена, 🔇 — замьючена. Жми, чтобы переключить."
QUIET_SET = "Тихие часы: {start}:00–{end}:00 МСК. Срочные 🚨 приходят всегда."
QUIET_OFF = "Тихие часы выключены."
QUIET_INVALID = "Формат: /quiet 23-08 (часы по МСК) или /quiet off."
OWNER_ONLY = "Команда доступна только владельцу."
SOURCE_NOT_FOUND = "Источник с таким id не найден. Список: /sources"
SOURCE_MUTED = "Источник #{id} выключен. Включить: /unmute_source {id}"
SOURCE_UNMUTED = "Источник #{id} включён."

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

BUTTON_DIGEST = "📰 Новости за сутки"
BUTTON_STATUS = "📊 Статус"
DIGEST_HEADER = "📰 Топ новостей за 24 часа (impact ≥ {threshold}):"
DIGEST_EMPTY = (
    "За последние сутки нет новостей с impact ≥ {threshold}. "
    "Снизить порог: /threshold N."
)
DIGEST_LIMIT = 15

STARTUP_ALERT = "🤖 Бот запущен. Пропущенное за время простоя будет доставлено."
HEALTH_ALERT = "⚠️ Коллектор «{name}» молчит уже {minutes} мин — проверь логи (data/sentinel.log)."
RSS_FEED_ALERT = "⚠️ RSS-фид «{title}»: {failures} неудач подряд — возможно, фид сломался."


def categories_label(muted: list[str]) -> str:
    return CATEGORIES_ALL if not muted else "все, кроме: " + ", ".join(muted)


def digest_line(
    *,
    impact: int,
    category: str,
    time_msk: str,
    summary_ru: str,
    url: str | None,
    is_private: bool,
) -> str:
    """Одна строка дайджеста: эмодзи, impact, время, кликабельный заголовок."""
    emoji = CATEGORY_EMOJI.get(category, CATEGORY_EMOJI["other"])
    label = summary_ru if len(summary_ru) <= 90 else summary_ru[:89] + "…"
    escaped = html.escape(label)
    if is_private:
        text = f"{escaped} ({PRIVATE_SOURCE})"
    elif url:
        text = f'<a href="{html.escape(url, quote=True)}">{escaped}</a>'
    else:
        text = escaped
    return f"{emoji} <b>{impact}</b>/10 · {time_msk} · {text}"


def digest(lines: list[str], threshold: int) -> str:
    """Собрать дайджест из готовых строк, не превышая лимит Telegram."""
    if not lines:
        return DIGEST_EMPTY.format(threshold=threshold)
    selected = list(lines[:DIGEST_LIMIT])
    while selected:
        text = DIGEST_HEADER.format(threshold=threshold) + "\n\n" + "\n".join(selected)
        if len(text) <= TG_MESSAGE_LIMIT:
            return text
        selected.pop()
    return DIGEST_EMPTY.format(threshold=threshold)


def calendar_announce(event: CalendarEvent, minutes: int) -> str:
    """Анонс макро-события за 60/5 минут (идёт в summary_ru календарного сообщения)."""
    time_msk = parse_iso(event.event_time).astimezone(_MSK).strftime("%H:%M")
    text = f"⏰ {event.title} ({event.country}) — через {minutes} мин, в {time_msk} МСК."
    parts = []
    if event.forecast:
        parts.append(f"прогноз {event.forecast}")
    if event.previous:
        parts.append(f"пред. {event.previous}")
    if parts:
        text += " " + ", ".join(parts).capitalize() + "."
    return text


def calendar_result(event: CalendarEvent, verdict: str | None) -> str:
    """«Факт vs прогноз» после публикации значения."""
    text = f"📊 {event.title} ({event.country}): факт {event.actual}"
    if event.forecast:
        text += f" vs прогноз {event.forecast}"
    if verdict:
        text += f" — {verdict}"
    text += "."
    return text


def sources_list(rows: list[tuple[int, str, str, bool, int]]) -> str:
    """Ответ владельцу на /sources."""
    lines = ["Источники (за 24ч собрано):"]
    for source_id, type_, title, enabled, count in rows:
        mark = "✅" if enabled else "🚫"
        lines.append(f"{mark} #{source_id} [{type_}] {title} — {count}")
    lines.append("\nВыключить/включить: /mute_source id, /unmute_source id")
    return "\n".join(lines)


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
