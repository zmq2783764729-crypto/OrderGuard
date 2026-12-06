import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.db.models.case import AnomalyCase
from app.db.models.logistics import LogisticsEvent
from app.db.models.order import Order
from app.domain.enums import AnomalyType, CaseStatus, RiskLevel
from app.services.case_query_service import CaseQueryError, CaseQueryService


NOW = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)


@pytest.fixture
async def data():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    order = Order(
                        id=uuid.uuid4(), tenant_id=uuid.uuid4(),
                        order_no=f"TEST-{uuid.uuid4().hex}",
                        status="SHIPPED", total_amount=Decimal("100.00"),
                    )
                    session.add(order)
                    await session.flush()
                    yield session, order, CaseQueryService(session)
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()


async def add_event(session, order, *, hours=60, tracking_no="TRACK-12345678", **updates):
    values = {
        "id": uuid.uuid4(), "tenant_id": order.tenant_id, "order_id": order.id,
        "carrier": "TEST", "tracking_no": tracking_no,
        "event_description": "到达转运中心", "event_at": NOW - timedelta(hours=hours),
        **updates,
    }
    event = LogisticsEvent(**values)
    session.add(event)
    await session.flush()
    return event


async def test_latest_logistics_is_queryable_without_case(data):
    session, order, service = data
    await add_event(session, order, hours=72)
    latest = await add_event(session, order, hours=60)
    result = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert result["order_id"] == str(order.id)
    assert result["order_no"] == order.order_no
    assert result["event_id"] == str(latest.id)
    assert result["hours_since_last_event"] == 60.0
    assert result["queried_at"] == NOW.isoformat()
    assert result["last_event_at"] == latest.event_at.isoformat()
    assert result["tracking_no_masked"] == "****5678"
    assert "tracking_no" not in result
    assert await session.scalar(
        select(func.count()).select_from(AnomalyCase).where(AnomalyCase.order_id == order.id)
    ) == 0


async def test_absent_logistics_keeps_fields_null_including_elapsed_time(data):
    _, order, service = data
    result = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    for field in (
        "event_id", "carrier", "tracking_no_masked", "last_event",
        "last_event_at", "hours_since_last_event",
    ):
        assert result[field] is None
    assert result["order_id"] == str(order.id)


@pytest.mark.parametrize("foreign_tenant", [False, True])
async def test_missing_and_foreign_orders_have_same_error(data, foreign_tenant):
    _, order, service = data
    with pytest.raises(CaseQueryError, match="^订单不存在$"):
        await service.get_logistics_by_order_no(
            uuid.uuid4() if foreign_tenant else order.tenant_id,
            order.order_no if foreign_tenant else "NOT-FOUND", NOW,
        )


async def test_newer_events_from_other_order_or_tenant_are_excluded(data):
    session, order, service = data
    expected = await add_event(session, order)
    await add_event(session, order, hours=1, tenant_id=uuid.uuid4())
    other = Order(
        tenant_id=order.tenant_id, order_no=f"TEST-{uuid.uuid4().hex}",
        status="SHIPPED", total_amount=Decimal("200.00"),
    )
    session.add(other)
    await session.flush()
    await add_event(session, other, hours=1)
    result = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert result["event_id"] == str(expected.id)
    assert result["hours_since_last_event"] == 60.0


@pytest.mark.parametrize("tracking_no,masked", [
    ("1", "****"), ("1234", "****"), ("12345", "****2345"),
])
async def test_short_tracking_numbers_remain_masked(data, tracking_no, masked):
    session, order, service = data
    await add_event(session, order, tracking_no=tracking_no)
    result = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert result["tracking_no_masked"] == masked


async def test_equal_event_times_use_deterministic_id_tiebreak(data):
    session, order, service = data
    await add_event(session, order, id=uuid.UUID(int=1))
    latest = await add_event(session, order, id=uuid.UUID(int=2))
    result = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert result["event_id"] == str(latest.id)


async def test_repeated_query_reads_new_event_instead_of_old_result(data):
    session, order, service = data
    await add_event(session, order)
    first = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    latest = await add_event(session, order, hours=1)
    second = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert first["hours_since_last_event"] == 60.0
    assert second["hours_since_last_event"] == 1.0
    assert second["event_id"] == str(latest.id)


async def test_original_case_query_retains_its_response_contract(data):
    session, order, service = data
    await add_event(session, order)
    case = AnomalyCase(
        tenant_id=order.tenant_id, order_id=order.id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED, status=CaseStatus.DETECTED,
        risk_level=RiskLevel.MEDIUM, rule_version="test-v1", detected_at=NOW,
    )
    session.add(case)
    await session.flush()
    original = await service.get_logistics_for_case(order.tenant_id, case.id, NOW)
    by_order = await service.get_logistics_by_order_no(order.tenant_id, order.order_no, NOW)
    assert set(original) == {
        "event_id", "carrier", "tracking_no_masked", "last_event",
        "last_event_at", "hours_since_last_event",
    }
    assert original == {field: by_order[field] for field in original}
