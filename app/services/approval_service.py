import uuid

from sqlalchemy import select

from app.db.models.approval import Approval
from app.db.repositories.plan_repository import PlanRepository
from app.domain.enums import CaseStatus, RiskLevel
from app.services.case_transition_service import CaseTransitionService
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import ActionPlan
from app.api.schemas.approval import ApprovalRequest
from app.core.clock import Clock
from app.core.config import get_settings
from app.db.models.action_plan import ActionPlanVersion
from app.db.models.case import AnomalyCase
from app.domain.plan_hash import calculate_plan_hash
from app.domain.plan_validator import PlanValidator


class ApprovalConflict(ValueError):
    pass


class ApprovalService:
    def __init__(
        self,
        session: AsyncSession,
        clock: Clock,
    ):
        self.session = session
        self.clock = clock
    async def approve(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        request: ApprovalRequest,
        actor_id: str,
        actor_role: str,
    ) -> Approval:
        try:
            if actor_role not in {"OPERATOR", "SUPERVISOR"}:
                raise PermissionError("当前身份没有审批权限")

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

            if case.status != CaseStatus.WAITING_APPROVAL:
                raise ApprovalConflict("Case当前不处于待审批状态")

            repository = PlanRepository(self.session)
            saved_plan = await repository.get_latest_for_case(
                tenant_id=tenant_id,
                case_id=case_id,
            )

            if saved_plan is None:
                raise ApprovalConflict("Case没有处理计划")

            plan = self._validate_plan(
                case=case,
                saved_plan=saved_plan,
                request=request,
            )

            if (
                plan.risk_level == RiskLevel.HIGH
                and actor_role != "SUPERVISOR"
            ):
                raise PermissionError("高风险计划需要主管审批")

            approval = Approval(
                case_id=case.id,
                plan_id=saved_plan.id,
                plan_hash=saved_plan.plan_hash,
                actor_id=actor_id,
                decision="APPROVED",
                comment=request.comment,
            )
            self.session.add(approval)

            transition_service = CaseTransitionService(
                session=self.session,
                clock=self.clock,
            )
            await transition_service.transition_in_current_transaction(
                case=case,
                target=CaseStatus.EXECUTING,
            )

            await self.session.commit()
            return approval

        except Exception:
            await self.session.rollback()
            raise
    def _validate_plan(
        self,
        case: AnomalyCase,
        saved_plan: ActionPlanVersion,
        request: ApprovalRequest,
    ) -> ActionPlan:
        if (
            saved_plan.id != request.plan_id
            or saved_plan.case_id != case.id
            or saved_plan.tenant_id != case.tenant_id
        ):
            raise ApprovalConflict("计划不属于当前Case或不是当前版本")

        if not saved_plan.is_valid:
            raise ApprovalConflict("该计划未通过业务校验")

        if request.plan_hash != saved_plan.plan_hash:
            raise ApprovalConflict("计划哈希不一致，请刷新页面")

        try:
            plan = ActionPlan.model_validate(saved_plan.plan_json)
        except ValidationError as exc:
            raise ApprovalConflict("保存的计划格式无效") from exc

        if calculate_plan_hash(plan) != saved_plan.plan_hash:
            raise ApprovalConflict("计划内容与保存的哈希不一致")

        if plan.missing_information:
            raise ApprovalConflict("计划信息不完整，不能批准执行")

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
            raise ApprovalConflict(
                "计划不符合当前规则："
                + "；".join(validation.errors)
            )

        return plan