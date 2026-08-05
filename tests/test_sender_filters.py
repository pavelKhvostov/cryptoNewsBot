"""§11: sender-фильтры — порог, mute категории, тихие часы (🚨 проходит), антифлуд (🚨 проходит)."""
from __future__ import annotations

from src.delivery.sender import in_quiet_hours, passes_filters
from src.models import Subscriber

URGENT = 9
MAX_PER_HOUR = 6


def make_subscriber(
    min_impact: int = 6,
    muted_categories: list[str] | None = None,
    quiet_hours: str | None = None,
) -> Subscriber:
    return Subscriber(
        chat_id=1,
        username="user",
        first_name="User",
        is_active=True,
        is_owner=False,
        min_impact=min_impact,
        muted_categories=muted_categories or [],
        quiet_hours=quiet_hours,
    )


def check(
    impact: int,
    subscriber: Subscriber,
    deliveries_last_hour: int = 0,
    msk_hour: int = 12,
    category: str = "market",
) -> bool:
    return passes_filters(
        impact=impact,
        category=category,
        subscriber=subscriber,
        deliveries_last_hour=deliveries_last_hour,
        msk_hour=msk_hour,
        urgent_impact=URGENT,
        max_posts_per_hour=MAX_PER_HOUR,
    )


def test_below_threshold_filtered() -> None:
    assert not check(5, make_subscriber(min_impact=6))
    assert check(6, make_subscriber(min_impact=6))


def test_muted_category_filtered() -> None:
    subscriber = make_subscriber(muted_categories=["whale"])
    assert not check(8, subscriber, category="whale")
    assert check(8, subscriber, category="hack")


def test_quiet_hours_filters_normal_but_not_urgent() -> None:
    subscriber = make_subscriber(quiet_hours="23-08")
    assert not check(7, subscriber, msk_hour=23)
    assert not check(7, subscriber, msk_hour=3)
    assert check(7, subscriber, msk_hour=12)
    assert check(9, subscriber, msk_hour=23)  # 🚨 приходят всегда


def test_antiflood_filters_normal_but_not_urgent() -> None:
    subscriber = make_subscriber()
    assert not check(7, subscriber, deliveries_last_hour=MAX_PER_HOUR)
    assert check(7, subscriber, deliveries_last_hour=MAX_PER_HOUR - 1)
    assert check(9, subscriber, deliveries_last_hour=MAX_PER_HOUR)  # 🚨 без антифлуда


def test_in_quiet_hours_wraps_midnight() -> None:
    assert in_quiet_hours("23-08", 23)
    assert in_quiet_hours("23-08", 0)
    assert in_quiet_hours("23-08", 7)
    assert not in_quiet_hours("23-08", 8)
    assert not in_quiet_hours("23-08", 12)
    assert in_quiet_hours("09-18", 12)
    assert not in_quiet_hours("09-18", 20)
    assert not in_quiet_hours(None, 3)
    assert not in_quiet_hours("мусор", 3)
