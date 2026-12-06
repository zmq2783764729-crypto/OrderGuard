import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import ActionPlan
from app.db.models.action_plan import ActionPlanVersion
from app.db.models.case import AnomalyCase
from app.domain.plan_hash import calculate_plan_hash
from app.domain.plan_validator import PlanValidationResult


class PlanRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_latest_for_case(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
    ) -> ActionPlanVersion | None:
        return await self.session.scalar(
            select(ActionPlanVersion)
            .where(
                ActionPlanVersion.tenant_id == tenant_id,
                ActionPlanVersion.case_id == case_id,
            )
            .order_by(ActionPlanVersion.version.desc())
            .limit(1)
        )
    
    async def save_version(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        plan: ActionPlan,
        validation: PlanValidationResult,
    ) -> ActionPlanVersion:
        # 锁定所属Case，避免同时分配相同的计划版本号
        existing_case_id = await self.session.scalar(
            select(AnomalyCase.id)
            .where(
                AnomalyCase.id == case_id,
                AnomalyCase.tenant_id == tenant_id,
            )
            .with_for_update()
        )

        if existing_case_id is None:
            raise LookupError("Case不存在")

        latest_version = await self.session.scalar(
            select(func.max(ActionPlanVersion.version)).where(
                ActionPlanVersion.case_id == case_id,
                ActionPlanVersion.tenant_id == tenant_id,
            )
        )

        saved_plan = ActionPlanVersion(
            tenant_id=tenant_id,
            case_id=case_id,
            version=(latest_version or 0) + 1,
            plan_json=plan.model_dump(mode="json"),
            plan_hash=calculate_plan_hash(plan),
            risk_level=plan.risk_level,
            requires_approval=validation.requires_approval,
            is_valid=validation.valid,
            validation_errors=validation.errors,
        )

        self.session.add(saved_plan)
        await self.session.flush()

        return saved_plan