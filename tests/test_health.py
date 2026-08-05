"""Ф4: heartbeat-мониторинг — алерт при молчании коллектора, повтор не чаще раза в час."""
from __future__ import annotations

from src.ops.health import HealthMonitor


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_monitor() -> tuple[HealthMonitor, FakeClock]:
    clock = FakeClock()
    monitor = HealthMonitor(bot=None, owner_chat_id=None, time_fn=clock)
    monitor.register("RSS", timeout_seconds=600)
    return monitor, clock


def test_no_alert_while_fresh() -> None:
    monitor, clock = make_monitor()
    clock.now = 500
    assert monitor.check() == []


def test_alert_after_timeout() -> None:
    monitor, clock = make_monitor()
    clock.now = 700
    alerts = monitor.check()
    assert len(alerts) == 1
    assert "RSS" in alerts[0] and "11 мин" in alerts[0]


def test_alert_repeats_no_more_than_hourly() -> None:
    monitor, clock = make_monitor()
    clock.now = 700
    assert len(monitor.check()) == 1
    clock.now = 1300  # спустя 10 минут — молчание продолжается, но алерт уже был
    assert monitor.check() == []
    clock.now = 700 + 3600  # прошёл час — повторный алерт
    assert len(monitor.check()) == 1


def test_beat_resets_silence() -> None:
    monitor, clock = make_monitor()
    clock.now = 500
    monitor.beat("RSS")
    clock.now = 1000  # молчание 500с < 600с
    assert monitor.check() == []
    clock.now = 1200  # молчание 700с — алерт
    assert len(monitor.check()) == 1


def test_multiple_collectors_independent() -> None:
    clock = FakeClock()
    monitor = HealthMonitor(bot=None, owner_chat_id=None, time_fn=clock)
    monitor.register("RSS", timeout_seconds=600)
    monitor.register("FF-календарь", timeout_seconds=1500)
    clock.now = 700
    alerts = monitor.check()
    assert len(alerts) == 1 and "RSS" in alerts[0]  # календарь ещё в норме
    clock.now = 1600
    alerts = monitor.check()
    assert len(alerts) == 1 and "FF-календарь" in alerts[0]  # RSS в часовом гейте
