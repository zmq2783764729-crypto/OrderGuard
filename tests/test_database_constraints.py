import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models.action_plan import ActionPlanVersion
from app.db.models.execution import ActionExecution
from app.db.session import AsyncSessionFactory, engine
from app.db.models.case import AnomalyCase
from app.db.models.order import Order
from app.db.session import AsyncSessionFactory
from app.domain.enums import (
    AnomalyType,
    CaseStatus,
    RiskLevel,
    ActionType,
)

@pytest.fixture(autouse=True)
async def dispose_engine_after_test():
    yield
    await engine.dispose()

async def test_duplicate_active_case_is_rejected() -> None:
    tenant_id = uuid.uuid4()
    order_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    order = Order(
        id=order_id,
        tenant_id=tenant_id,
        order_no=f"TEST-{uuid.uuid4().hex}",
        status="SHIPPED",
        total_amount=Decimal("100.00"),
        paid_at=now,
        shipped_at=now,
    )

    first_case = AnomalyCase(
        tenant_id=tenant_id,
        order_id=order_id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.DETECTED,
        risk_level=RiskLevel.MEDIUM,
        rule_version="test-v1",
        detected_at=now,
    )

    duplicate_case = AnomalyCase(
        tenant_id=tenant_id,
        order_id=order_id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.INVESTIGATING,
        risk_level=RiskLevel.MEDIUM,
        rule_version="test-v1",
        detected_at=now,
    )

    async with AsyncSessionFactory() as session:
        try:
            session.add(order)
            await session.flush()

            session.add(first_case)
            await session.flush()

            session.add(duplicate_case)

            with pytest.raises(IntegrityError):
                await session.flush()
        finally:
            await session.rollback()


async def test_resolved_case_allows_new_active_case() -> None:
    tenant_id = uuid.uuid4()
    order_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    order = Order(
        id=order_id,
        tenant_id=tenant_id,
        order_no=f"TEST-{uuid.uuid4().hex}",
        status="SHIPPED",
        total_amount=Decimal("100.00"),
        paid_at=now,
        shipped_at=now,
    )

    resolved_case = AnomalyCase(
        tenant_id=tenant_id,
        order_id=order_id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.RESOLVED,
        risk_level=RiskLevel.MEDIUM,
        rule_version="test-v1",
        detected_at=now,
        resolved_at=now,
    )

    new_active_case = AnomalyCase(
        tenant_id=tenant_id,
        order_id=order_id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.DETECTED,
        risk_level=RiskLevel.MEDIUM,
        rule_version="test-v2",
        detected_at=now,
    )

    async with AsyncSessionFactory() as session:
        try:
            session.add(order)
            await session.flush()

            session.add(resolved_case)
            session.add(new_active_case)

            await session.flush()
        finally:
            await session.rollback()

async def test_duplicate_idempotency_key_is_rejected() -> None:
    tenant_id = uuid.uuid4()
    order_id = uuid.uuid4()
    case_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    order = Order(
        id=order_id,
        tenant_id=tenant_id,
        order_no=f"TEST-{uuid.uuid4().hex}",
        status="SHIPPED",
        total_amount=Decimal("100.00"),
        paid_at=now,
        shipped_at=now,
    )

    anomaly_case = AnomalyCase(
        id=case_id,
        tenant_id=tenant_id,
        order_id=order_id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.DETECTED,
        risk_level=RiskLevel.MEDIUM,
        rule_version="test-v1",
        detected_at=now,
    )

    plan = ActionPlanVersion(
        id=plan_id,
        tenant_id=tenant_id,
        case_id=case_id,
        version=1,
        plan_json={"actions": []},
        plan_hash="a" * 64,
        risk_level=RiskLevel.MEDIUM,
        requires_approval=True,
        is_valid=True,
        validation_errors=[],
    )

    idempotency_key = "b" * 64

    first_execution = ActionExecution(
        case_id=case_id,
        plan_id=plan_id,
        action_index=0,
        action_type=ActionType.NO_ACTION,
        idempotency_key=idempotency_key,
        status="PENDING",
        request_json={},
        result_json=None,
    )

    duplicate_execution = ActionExecution(
        case_id=case_id,
        plan_id=plan_id,
        action_index=0,
        action_type=ActionType.NO_ACTION,
        idempotency_key=idempotency_key,
        status="PENDING",
        request_json={},
        result_json=None,
    )

    async with AsyncSessionFactory() as session:
        try:
            session.add(order)
            await session.flush()

            session.add(anomaly_case)
            await session.flush()

            session.add(plan)
            await session.flush()

            session.add(first_execution)
            await session.flush()

            session.add(duplicate_execution)

            with pytest.raises(IntegrityError):
                await session.flush()
        finally:
            await session.rollback()