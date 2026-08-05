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


def test_digest_line_format() -> None:
    from src.delivery.templates import digest_line

    line = digest_line(
        impact=9, category="hack", time_msk="15:30",
        summary_ru="Взлом биржи на $80 млн", url="https://example.com/x", is_private=False,
    )
    assert line == '🔓 <b>9</b>/10 · 15:30 · <a href="https://example.com/x">Взлом биржи на $80 млн</a>'


def test_digest_line_private_and_long_summary() -> None:
    from src.delivery.templates import digest_line

    line = digest_line(
        impact=7, category="market", time_msk="10:00",
        summary_ru="Д" * 120, url=None, is_private=True,
    )
    assert "…" in line and "закрытого канала" in line and "<a " not in line


def test_digest_assembles_and_respects_limit() -> None:
    from src.delivery.templates import DIGEST_LIMIT, digest

    lines = [f"строка {i}" for i in range(30)]
    text = digest(lines, threshold=6)
    assert text.startswith("📰 Топ новостей за 24 часа (impact ≥ 6):")
    assert text.count("строка") == DIGEST_LIMIT
    assert len(text) <= TG_MESSAGE_LIMIT


def test_digest_empty() -> None:
    from src.delivery.templates import digest

    assert "нет новостей" in digest([], threshold=8)
    assert "8" in digest([], threshold=8)


def test_digest_drops_lines_when_over_limit() -> None:
    from src.delivery.templates import digest

    lines = ["х" * 500 for _ in range(15)]
    text = digest(lines, threshold=6)
    assert len(text) <= TG_MESSAGE_LIMIT
    assert text.count("х" * 500) < 15
