import pytest

from app.domain.enums import CaseStatus
from app.domain.state_machine import (
    InvalidCaseTransition,
    ensure_transition_allowed,
)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (
            CaseStatus.DETECTED,
            CaseStatus.INVESTIGATING,
        ),
        (
            CaseStatus.PLANNED,
            CaseStatus.WAITING_APPROVAL,
        ),
        (
            CaseStatus.EXECUTING,
            CaseStatus.MONITORING,
        ),
        (
            CaseStatus.MONITORING,
            CaseStatus.RESOLVED,
        ),
        (
            CaseStatus.EXECUTION_FAILED,
            CaseStatus.EXECUTING,
        ),
    ],
)
def test_allowed_transition_passes(
    current: CaseStatus,
    target: CaseStatus,
) -> None:
    ensure_transition_allowed(current, target)


def test_detected_cannot_jump_to_resolved() -> None:
    with pytest.raises(
        InvalidCaseTransition,
        match="不允许从DETECTED迁移到RESOLVED",
    ):
        ensure_transition_allowed(
            CaseStatus.DETECTED,
            CaseStatus.RESOLVED,
        )


@pytest.mark.parametrize(
    "terminal_status",
    [
        CaseStatus.RESOLVED,
        CaseStatus.ESCALATED,
        CaseStatus.CANCELLED,
        CaseStatus.PLAN_REJECTED,
        CaseStatus.NEED_MORE_INFORMATION,
    ],
)
def test_terminal_status_cannot_transition(
    terminal_status: CaseStatus,
) -> None:
    with pytest.raises(InvalidCaseTransition):
        ensure_transition_allowed(
            terminal_status,
            CaseStatus.INVESTIGATING,
        )


def test_status_cannot_transition_to_itself() -> None:
    with pytest.raises(InvalidCaseTransition):
        ensure_transition_allowed(
            CaseStatus.DETECTED,
            CaseStatus.DETECTED,
        )