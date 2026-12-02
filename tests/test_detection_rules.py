from datetime import datetime, timedelta, timezone

from app.domain.enums import AnomalyType, RiskLevel
from app.domain.rules import AnomalyRuleEngine, OrderSnapshot


NOW = datetime(
    2026,
    12,
    1,
    8,
    0,
    0,
    tzinfo=timezone.utc,
)

ENGINE = AnomalyRuleEngine(
    logistics_stalled_hours=48,
)


def make_snapshot(
    *,
    status: str = "SHIPPED",
    last_logistics_event_at: datetime | None,
) -> OrderSnapshot:
    return OrderSnapshot(
        order_id="test-order",
        status=status,
        paid_at=NOW - timedelta(hours=96),
        shipped_at=NOW - timedelta(hours=72),
        last_logistics_event_at=last_logistics_event_at,
        has_stock_shortage=False,
    )


def test_logistics_just_before_threshold_is_not_detected() -> None:
    snapshot = make_snapshot(
        last_logistics_event_at=(
            NOW - timedelta(
                hours=47,
                minutes=59,
                seconds=59,
            )
        ),
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert results == []


def test_logistics_at_exact_threshold_is_detected() -> None:
    snapshot = make_snapshot(
        last_logistics_event_at=NOW - timedelta(hours=48),
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert len(results) == 1

    result = results[0]

    assert result.detected is True
    assert result.anomaly_type == AnomalyType.LOGISTICS_STALLED
    assert result.risk_level == RiskLevel.MEDIUM
    assert result.detected_at == NOW
    assert result.rule_version == "2026-11-v1"
    assert len(result.evidence) == 1
    assert (
        result.evidence[0].field_name
        == "last_logistics_event_at"
    )


def test_logistics_60_hours_old_is_detected() -> None:
    snapshot = make_snapshot(
        last_logistics_event_at=NOW - timedelta(hours=60),
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert len(results) == 1
    assert (
        results[0].anomaly_type
        == AnomalyType.LOGISTICS_STALLED
    )


def test_order_not_shipped_is_not_detected() -> None:
    snapshot = make_snapshot(
        status="PAID",
        last_logistics_event_at=(
            NOW - timedelta(hours=60)
        ),
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert results == []


def test_missing_logistics_event_is_not_detected() -> None:
    snapshot = make_snapshot(
        last_logistics_event_at=None,
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert results == []


def test_recovered_logistics_is_not_detected() -> None:
    snapshot = make_snapshot(
        last_logistics_event_at=NOW - timedelta(hours=1),
    )

    results = ENGINE.detect_all(snapshot, NOW)

    assert results == []