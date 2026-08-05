"""Формат сообщения: текст новости → влияние на крипту → мета; без ссылок; лимит 4096."""
from __future__ import annotations

from src.delivery.templates import TG_MESSAGE_LIMIT, format_news


def build(**overrides: object) -> str:
    params: dict = dict(
        summary_ru="ФРС сохранила ставку.",
        detail_ru="Подробный пересказ новости в несколько предложений с фактами и цифрами.",
        market_ru="Умеренно позитивно для BTC: пауза ФРС снижает давление на рисковые активы.",
        impact=8,
        category="macro",
        sentiment="bearish",
        coins=["BTC", "ETH"],
        time_msk="15:30",
        source_title="CoinDesk",
        is_private=False,
        urgent_impact=9,
    )
    params.update(overrides)
    return format_news(**params)


def test_order_news_text_then_market_impact() -> None:
    text = build()
    assert text.startswith("🏦 <b>ФРС сохранила ставку.</b>")
    news_pos = text.find("Подробный пересказ")
    market_pos = text.find("💡 <b>Влияние на крипту:</b>")
    meta_pos = text.find("▼ · impact 8/10 · BTC, ETH")
    assert 0 < news_pos < market_pos < meta_pos


def test_no_links_in_message() -> None:
    text = build()
    assert "<a " not in text and "http" not in text
    assert "CoinDesk" in text  # источник упомянут просто текстом


def test_no_market_block_when_empty() -> None:
    text = build(market_ru="")
    assert "Влияние на крипту" not in text


def test_detail_equal_to_summary_skipped() -> None:
    text = build(detail_ru="ФРС сохранила ставку.")
    assert text.count("ФРС сохранила ставку.") == 1


def test_urgent_marker_and_private_source() -> None:
    text = build(impact=9, is_private=True)
    assert text.startswith("🚨 ")
    assert "по данным закрытого канала" in text
    assert "CoinDesk" not in text


def test_long_summary_not_truncated_detail_is() -> None:
    summary = "Д" * 2000
    detail = "П" * 5000
    text = build(summary_ru=summary, detail_ru=detail)
    assert summary in text  # summary_ru не усекается
    assert len(text) <= TG_MESSAGE_LIMIT


def test_message_fits_telegram_limit() -> None:
    assert len(build(detail_ru="х" * 10000)) <= TG_MESSAGE_LIMIT
    assert len(build(detail_ru="х" * 10000, market_ru="в" * 500)) <= TG_MESSAGE_LIMIT