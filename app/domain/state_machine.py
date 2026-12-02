from app.domain.enums import CaseStatus


ALLOWED_TRANSITIONS: dict[CaseStatus, set[CaseStatus]] = {
    CaseStatus.DETECTED: {
        CaseStatus.INVESTIGATING,
        CaseStatus.CANCELLED,
    },
    CaseStatus.INVESTIGATING: {
        CaseStatus.PLANNED,
        CaseStatus.NEED_MORE_INFORMATION,
        CaseStatus.ESCALATED,
    },
    CaseStatus.PLANNED: {
        CaseStatus.WAITING_APPROVAL,
        CaseStatus.EXECUTING,
        CaseStatus.ESCALATED,
    },
    CaseStatus.WAITING_APPROVAL: {
        CaseStatus.EXECUTING,
        CaseStatus.PLAN_REJECTED,
        CaseStatus.ESCALATED,
    },
    CaseStatus.EXECUTING: {
        CaseStatus.MONITORING,
        CaseStatus.RESOLVED,
        CaseStatus.EXECUTION_FAILED,
        CaseStatus.ESCALATED,
    },
    CaseStatus.MONITORING: {
        CaseStatus.INVESTIGATING,
        CaseStatus.RESOLVED,
        CaseStatus.ESCALATED,
    },
    CaseStatus.EXECUTION_FAILED: {
        CaseStatus.EXECUTING,
        CaseStatus.ESCALATED,
    },
}


class InvalidCaseTransition(ValueError):
    pass


def ensure_transition_allowed(
    current: CaseStatus,
    target: CaseStatus,
) -> None:
    allowed_targets = ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed_targets:
        raise InvalidCaseTransition(
            f"不允许从{current.value}迁移到{target.value}"
        )
