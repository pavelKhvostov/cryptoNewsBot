"""Формат сообщения: разворачиваемый пересказ, отсутствие усечения summary_ru, лимит 4096."""
from __future__ import annotations

from src.delivery.templates import TG_MESSAGE_LIMIT, format_news


def build(**overrides: object) -> str:
    params: dict = dict(
        summary_ru="ФРС сохранила ставку.",
        detail_ru="Подробный пересказ новости в несколько предложений.",
        impact=8,
        category="macro",
        sentiment="bearish",
        coins=["BTC", "ETH"],
        time_msk="15:30",
        source_title="CoinDesk",
        url="https://example.com/news",
        is_private=False,
        urgent_impact=9,
    )
    params.update(overrides)
    return format_news(**params)


def test_detail_rendered_as_expandable_quote() -> None:
    text = build()
    assert "<blockquote expandable>Подробный пересказ" in text
    assert text.startswith("🏦 <b>ФРС сохранила ставку.</b>")
    assert "▼ · impact 8/10 · BTC, ETH" in text
    assert '<a href="https://example.com/news">CoinDesk</a>' in text


def test_no_detail_no_quote() -> None:
    text = build(detail_ru="")
    assert "<blockquote" not in text


def test_detail_equal_to_summary_skipped() -> None:
    text = build(detail_ru="ФРС сохранила ставку.")
    assert "<blockquote" not in text


def test_urgent_marker_and_private_source() -> None:
    text = build(impact=9, is_private=True, url=None)
    assert text.startswith("🚨 ")
    assert "по данным закрытого канала" in text


def test_long_summary_not_truncated_detail_is() -> None:
    summary = "Д" * 2000
    detail = "П" * 5000
    text = build(summary_ru=summary, detail_ru=detail)
    assert summary in text  # summary_ru не усекается
    assert len(text) <= TG_MESSAGE_LIMIT


def test_message_fits_telegram_limit() -> None:
    assert len(build(detail_ru="х" * 10000)) <= TG_MESSAGE_LIMIT
