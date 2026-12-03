from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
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
    ) -> ActionPlanVersion:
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

            await self.transition_service.transition_in_current_transaction(
                case=case,
                target=CaseStatus.INVESTIGATING,
            )

            plan = await run_investigation(context)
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

            await self.session.commit()
            return saved_plan

        except Exception:
            await self.session.rollback()
            raise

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