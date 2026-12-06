from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import asyncio
import uuid
from datetime import datetime, timezone, timedelta
from app.core.config import get_settings

from app.agent.context import AgentContext
from app.agent.runner import run_investigation
from app.domain.enums import CaseStatus
from app.agent.schemas import ActionPlan
from app.core.clock import Clock
from app.db.models.action_plan import ActionPlanVersion
from app.db.models.case import AnomalyCase
from app.db.repositories.plan_repository import PlanRepository
from app.domain.plan_validator import PlanValidator
from app.services.case_transition_service import CaseTransitionService


class InvestigationConflict(ValueError):
    pass


class InvestigationService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
    ):
        self.session = session
        self.clock = clock
        self.plan_repository = PlanRepository(session)
        self.plan_validator = PlanValidator()
        self.transition_service = CaseTransitionService(
            session=session,
            clock=clock,
        )

    async def investigate(
        self,
        context: AgentContext,
        *,
        expected_version: int | None = None,
    ) -> ActionPlanVersion:
        attempt_id = uuid.uuid4()
        claimed_version = None
        try:
            case = await self.session.scalar(
                select(AnomalyCase)
                .where(
                    AnomalyCase.id == context.case_id,
                    AnomalyCase.tenant_id == context.tenant_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )

            if case is None:
                raise LookupError("Case不存在")
            if expected_version is not None and case.version != expected_version:
                raise InvestigationConflict("Case 版本已变化，请重新确认")

            await self.transition_service.transition_in_current_transaction(
                case=case,
                target=CaseStatus.INVESTIGATING,
            )
            case.investigation_attempt_id = attempt_id
            case.investigation_started_at = datetime.now(timezone.utc)
            claimed_version = case.version
            await self.session.commit()

            # No row lock or business transaction is held during the model call.
            plan = await asyncio.wait_for(
                run_investigation(context), timeout=get_settings().investigation_timeout_seconds,
            )
            case = await self.session.scalar(
                select(AnomalyCase).where(
                    AnomalyCase.id == context.case_id, AnomalyCase.tenant_id == context.tenant_id,
                ).with_for_update().execution_options(populate_existing=True)
            )
            if case is None or case.status != CaseStatus.INVESTIGATING or case.version != claimed_version or case.investigation_attempt_id != attempt_id:
                raise InvestigationConflict("调查对象已被更新，未保存过期结果")
            saved_plan = await self._save_plan(case, plan)

            if not saved_plan.is_valid:
                target = CaseStatus.ESCALATED
            elif plan.missing_information:
                target = CaseStatus.NEED_MORE_INFORMATION
            else:
                await self.transition_service.transition_in_current_transaction(
                    case=case,
                    target=CaseStatus.PLANNED,
                )

                target = (
                    CaseStatus.WAITING_APPROVAL
                    if saved_plan.requires_approval
                    else CaseStatus.EXECUTING
                )

            await self.transition_service.transition_in_current_transaction(
                case=case,
                target=target,
            )
            case.investigation_attempt_id = None
            case.investigation_started_at = None
            await self.session.commit()
            return saved_plan

        except BaseException:
            await self.session.rollback()
            if claimed_version is not None:
                await asyncio.shield(self._fail_owned_attempt(context, attempt_id, claimed_version))
            raise

    async def _fail_owned_attempt(self, context, attempt_id, version):
        case = await self.session.scalar(select(AnomalyCase).where(
            AnomalyCase.id == context.case_id, AnomalyCase.tenant_id == context.tenant_id,
        ).with_for_update().execution_options(populate_existing=True))
        if case is not None and case.status == CaseStatus.INVESTIGATING and case.version == version and case.investigation_attempt_id == attempt_id:
            await self.transition_service.transition_in_current_transaction(case, CaseStatus.ESCALATED)
            case.retry_count += 1
            case.investigation_attempt_id = None
            case.investigation_started_at = None
        await self.session.commit()

    async def recover_stale(self, tenant_id):
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=get_settings().investigation_timeout_seconds + 30)
        cases = await self.session.scalars(select(AnomalyCase).where(
            AnomalyCase.tenant_id == tenant_id, AnomalyCase.status == CaseStatus.INVESTIGATING,
            AnomalyCase.investigation_started_at < cutoff,
        ).with_for_update(skip_locked=True))
        count = 0
        for case in cases:
            await self.transition_service.transition_in_current_transaction(case, CaseStatus.ESCALATED)
            case.retry_count += 1
            case.investigation_attempt_id = None
            case.investigation_started_at = None
            count += 1
        await self.session.commit()
        return count

    async def _save_plan(
        self,
        case: AnomalyCase,
        plan: ActionPlan,
    ) -> ActionPlanVersion:
        settings = get_settings()

        validation = self.plan_validator.validate(
            plan=plan,
            case_anomaly_type=case.anomaly_type,
            now=self.clock.now(),
            escalation_allowed=(
                    case.monitor_count >= settings.max_monitor_count
            ),
        )

        return await self.plan_repository.save_version(
            tenant_id=case.tenant_id,
            case_id=case.id,
            plan=plan,
            validation=validation,
        )
