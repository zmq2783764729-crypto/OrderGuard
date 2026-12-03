import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import Clock
from app.db.models.case import AnomalyCase
from app.domain.enums import CaseStatus
from app.domain.state_machine import ensure_transition_allowed


class CaseNotFoundError(LookupError):
    pass


class CaseTransitionService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
    ):
        self.session = session
        self.clock = clock

    async def transition(
        self,
        case_id: uuid.UUID,
        tenant_id: uuid.UUID,
        target: CaseStatus,
    ) -> AnomalyCase:
        statement = (
            select(AnomalyCase)
            .where(
                AnomalyCase.id == case_id,
                AnomalyCase.tenant_id == tenant_id,
            )
            .with_for_update()
        )

        case = await self.session.scalar(statement)

        if case is None:
            raise CaseNotFoundError(
                f"Case不存在：{case_id}"
            )

        await self.transition_in_current_transaction(
            case=case,
            target=target,
        )

        await self.session.commit()
        return case
    async def transition_in_current_transaction(
        self,
        case: AnomalyCase,
        target: CaseStatus,
    ) -> AnomalyCase:
        ensure_transition_allowed(
            current=case.status,
            target=target,
        )

        case.status = target
        case.version += 1

        if target == CaseStatus.RESOLVED:
            case.resolved_at = self.clock.now()
            case.next_check_at = None

        await self.session.flush()
        return case