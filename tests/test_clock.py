from datetime import datetime, timedelta, timezone

from app.core.clock import FixedClock, SystemClock


def test_system_clock_returns_utc_time() -> None:
    now = SystemClock().now()

    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_fixed_clock_returns_exact_time() -> None:
    fixed_now = datetime(
        2026,
        12,
        1,
        8,
        0,
        0,
        tzinfo=timezone.utc,
    )
    clock = FixedClock(fixed_now)

    assert clock.now() == fixed_now
    assert clock.now() == clock.now()