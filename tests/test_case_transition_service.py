import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.clock import FixedClock
from app.db.models.case import AnomalyCase
from app.db.models.order import Order
from app.db.session import AsyncSessionFactory, engine
from app.domain.enums import (
    AnomalyType,
    CaseStatus,
    RiskLevel,
)
from app.domain.state_machine import InvalidCaseTransition
from app.services.case_transition_service import (
    CaseTransitionService,
)


NOW = datetime(
    2026,
    12,
    3,
    8,
    0,
    0,
    tzinfo=timezone.utc,
)


async def test_case_transition_flow() -> None:
    tenant_id = uuid.uuid4()
    order_id = uuid.uuid4()
    case_id = uuid.uuid4()

    try:
        async with AsyncSessionFactory() as session:
            order = Order(
                id=order_id,
                tenant_id=tenant_id,
                order_no=f"TEST-{uuid.uuid4().hex}",
                status="SHIPPED",
                total_amount=Decimal("100.00"),
                paid_at=NOW - timedelta(hours=72),
                shipped_at=NOW - timedelta(hours=60),
            )
            session.add(order)
            await session.flush()

            anomaly_case = AnomalyCase(
                id=case_id,
                tenant_id=tenant_id,
                order_id=order_id,
                anomaly_type=(
                    AnomalyType.LOGISTICS_STALLED
                ),
                status=CaseStatus.DETECTED,
                risk_level=RiskLevel.MEDIUM,
                rule_version="test-v1",
                detection_evidence=[],
                detected_at=NOW,
                next_check_at=NOW + timedelta(hours=12),
            )
            session.add(anomaly_case)
            await session.commit()

            service = CaseTransitionService(
                session=session,
                clock=FixedClock(NOW),
            )

            investigating_case = await service.transition(
                case_id=case_id,
                tenant_id=tenant_id,
                target=CaseStatus.INVESTIGATING,
            )

            assert (
                investigating_case.status
                == CaseStatus.INVESTIGATING
            )
            assert investigating_case.version == 2

            with pytest.raises(InvalidCaseTransition):
                await service.transition(
                    case_id=case_id,
                    tenant_id=tenant_id,
                    target=CaseStatus.RESOLVED,
                )

            # 非法迁移后释放行锁和当前事务
            await session.rollback()

            planned_case = await service.transition(
                case_id=case_id,
                tenant_id=tenant_id,
                target=CaseStatus.PLANNED,
            )
            assert planned_case.version == 3

            executing_case = await service.transition(
                case_id=case_id,
                tenant_id=tenant_id,
                target=CaseStatus.EXECUTING,
            )
            assert executing_case.version == 4

            resolved_case = await service.transition(
                case_id=case_id,
                tenant_id=tenant_id,
                target=CaseStatus.RESOLVED,
            )

            assert resolved_case.status == CaseStatus.RESOLVED
            assert resolved_case.version == 5
            assert resolved_case.resolved_at == NOW
            assert resolved_case.next_check_at is None

    finally:
        async with AsyncSessionFactory() as cleanup_session:
            case = await cleanup_session.get(
                AnomalyCase,
                case_id,
            )
            if case is not None:
                await cleanup_session.delete(case)
                await cleanup_session.flush()

            order = await cleanup_session.get(
                Order,
                order_id,
            )
            if order is not None:
                await cleanup_session.delete(order)

            await cleanup_session.commit()

        await engine.dispose()