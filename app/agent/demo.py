import asyncio
from uuid import UUID

from sqlalchemy import select

from app.agent.context import AgentContext
import json
from app.services.investigation_service import InvestigationService
from app.core.clock import FixedClock
from app.db.models.case import AnomalyCase
from app.db.seed import DEMO_NOW, DEMO_TENANT_ID
from app.db.session import AsyncSessionFactory, engine
from app.domain.enums import AnomalyType, CaseStatus


STALLED_ORDER_ID = UUID(
    "00000000-0000-0000-0000-000000000102"
)


async def main() -> None:
    try:
        async with AsyncSessionFactory() as session:
            case_id = await session.scalar(
                select(AnomalyCase.id)
                .where(
                    AnomalyCase.tenant_id == DEMO_TENANT_ID,
                    AnomalyCase.order_id == STALLED_ORDER_ID,
                    AnomalyCase.anomaly_type
                    == AnomalyType.LOGISTICS_STALLED,
                    AnomalyCase.status.not_in(
                        [
                            CaseStatus.RESOLVED,
                            CaseStatus.CANCELLED,
                        ]
                    ),
                )
                .limit(1)
            )

        if case_id is None:
            raise RuntimeError("没有找到停滞演示订单的活动Case")

        context = AgentContext(
            case_id=case_id,
            tenant_id=DEMO_TENANT_ID,
            session_factory=AsyncSessionFactory,
            clock=FixedClock(DEMO_NOW),
        )

        print("开始调查，请等待模型返回……")

        async with AsyncSessionFactory() as session:
            service = InvestigationService(
                session=session,
                clock=context.clock,
            )
            saved_plan = await service.investigate(context)

            print("计划ID：", saved_plan.id)
            print("版本：", saved_plan.version)
            print("校验通过：", saved_plan.is_valid)
            print(
                json.dumps(
                    saved_plan.plan_json,
                    ensure_ascii=False,
                    indent=2,
                )
            )

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())