import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.db.repositories.plan_repository import PlanRepository
from app.domain.enums import CaseStatus
from app.domain.plan_validator import PlanValidator
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import ActionPlan
from app.core.clock import Clock
from app.db.models.action_plan import ActionPlanVersion
from app.db.models.approval import Approval
from app.db.models.case import AnomalyCase
from app.domain.plan_hash import calculate_plan_hash


class ExecutionConflict(ValueError):
    pass


class ExecutionService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
    ):
        self.session = session
        self.clock = clock
    async def _load_approved_plan(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        approval_id: uuid.UUID,
    ) -> tuple[AnomalyCase, ActionPlanVersion, ActionPlan]:
        case = await self.session.scalar(
            select(AnomalyCase)
            .where(
                AnomalyCase.id == case_id,
                AnomalyCase.tenant_id == tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        if case is None:
            raise LookupError("Case不存在")

        if case.status != CaseStatus.EXECUTING:
            raise ExecutionConflict("Case当前不处于执行状态")

        saved_plan = await PlanRepository(
            self.session
        ).get_latest_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
        )

        if saved_plan is None:
            raise ExecutionConflict("Case没有处理计划")

        approval = await self.session.scalar(
            select(Approval).where(
                Approval.id == approval_id,
                Approval.case_id == case_id,
            )
        )

        if approval is None:
            raise ExecutionConflict("审批记录不存在")

        plan = self._validate_approval(
            case=case,
            saved_plan=saved_plan,
            approval=approval,
        )

        if plan.missing_information:
            raise ExecutionConflict("计划信息不完整，不能执行")

        settings = get_settings()
        validation = PlanValidator().validate(
            plan=plan,
            case_anomaly_type=case.anomaly_type,
            now=self.clock.now(),
            escalation_allowed=(
                case.monitor_count >= settings.max_monitor_count
            ),
        )

        if not validation.valid:
            raise ExecutionConflict(
                "计划不符合当前规则："
                + "；".join(validation.errors)
            )

        return case, saved_plan, plan

    def _validate_approval(
        self,
        case: AnomalyCase,
        saved_plan: ActionPlanVersion,
        approval: Approval,
    ) -> ActionPlan:
        if (
            saved_plan.case_id != case.id
            or saved_plan.tenant_id != case.tenant_id
            or approval.case_id != case.id
            or approval.plan_id != saved_plan.id
        ):
            raise ExecutionConflict("Case、计划和审批记录不匹配")

        if approval.decision != "APPROVED":
            raise ExecutionConflict("计划未被批准")

        if not saved_plan.is_valid:
            raise ExecutionConflict("计划未通过业务校验")

        try:
            plan = ActionPlan.model_validate(saved_plan.plan_json)
        except ValidationError as exc:
            raise ExecutionConflict("计划格式无效") from exc

        actual_hash = calculate_plan_hash(plan)

        if (
            actual_hash != saved_plan.plan_hash
            or actual_hash != approval.plan_hash
        ):
            raise ExecutionConflict("计划内容与审批时不一致")

        return plan