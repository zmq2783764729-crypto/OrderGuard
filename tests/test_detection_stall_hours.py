from datetime import datetime, timedelta, timezone

import pytest

from app.domain.detection import calculate_detection_stall_hours


DETECTED_AT = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)


def evidence(value):
    return [{"field_name": "last_logistics_event_at", "observed_value": value}]


@pytest.mark.parametrize("value", [
    "2026-11-28T20:00:00+00:00", "2026-11-28T20:00:00Z", "2026-11-29T04:00:00+08:00",
])
def test_reported_cross_day_example_is_60_not_36_hours(value):
    assert calculate_detection_stall_hours(DETECTED_AT, evidence(value)) == 60.0


@pytest.mark.parametrize("value", [None, 123, "invalid", "2026-11-28T20:00:00", "2026-12-02T08:00:00Z"])
def test_missing_invalid_naive_or_future_timestamp_does_not_become_zero(value):
    assert calculate_detection_stall_hours(DETECTED_AT, evidence(value)) is None


def test_missing_and_ambiguous_evidence_are_not_guessed():
    valid = evidence("2026-11-28T20:00:00Z")
    assert calculate_detection_stall_hours(DETECTED_AT, []) is None
    assert calculate_detection_stall_hours(DETECTED_AT, valid + valid) is None
    assert calculate_detection_stall_hours(DETECTED_AT.replace(tzinfo=None), valid) is None


def test_zero_elapsed_time_is_distinct_from_invalid_data():
    assert calculate_detection_stall_hours(DETECTED_AT, evidence(DETECTED_AT.isoformat())) == 0.0


def test_fractional_hours_are_not_rounded_across_rule_boundary():
    value = (DETECTED_AT - timedelta(hours=48) + timedelta(seconds=1)).isoformat()
    assert calculate_detection_stall_hours(DETECTED_AT, evidence(value)) < 48
