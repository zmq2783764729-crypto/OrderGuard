import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.db.models.case import AnomalyCase
from app.db.models.order import Order
from app.db.repositories.case_repository import CaseRepository
from app.domain.enums import AnomalyType, CaseStatus, RiskLevel


NOW = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)


@pytest.fixture
async def data():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    tenant_id = uuid.uuid4()
                    orders = [Order(
                        tenant_id=tenant_id if index < 2 else uuid.uuid4(),
                        order_no=f"TEST-{uuid.uuid4().hex}",
                        status="SHIPPED", total_amount=Decimal("100.00"),
                    ) for index in range(3)]
                    session.add_all(orders)
                    await session.flush()
                    cases = []
                    for index, (order, status) in enumerate([
                        (orders[0], CaseStatus.RESOLVED),
                        (orders[0], CaseStatus.DETECTED),
                        (orders[1], CaseStatus.DETECTED),
                        (orders[2], CaseStatus.DETECTED),
                    ]):
                        cases.append(AnomalyCase(
                            tenant_id=order.tenant_id, order_id=order.id,
                            anomaly_type=AnomalyType.LOGISTICS_STALLED,
                            status=status, risk_level=RiskLevel.MEDIUM,
                            rule_version="test-v1", detected_at=NOW + timedelta(minutes=index),
                        ))
                    session.add_all(cases)
                    await session.flush()
                    yield CaseRepository(session), orders, cases
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()


async def test_order_filter_retains_all_matching_cases_including_history(data):
    repository, orders, cases = data
    result = await repository.list_cases(orders[0].tenant_id, order_id=orders[0].id)
    assert [case.id for case in result] == [cases[1].id, cases[0].id]


async def test_order_and_status_filters_apply_together(data):
    repository, orders, cases = data
    result = await repository.list_cases(
        orders[0].tenant_id, order_id=orders[0].id, status=CaseStatus.DETECTED,
    )
    assert [case.id for case in result] == [cases[1].id]


async def test_foreign_order_cannot_be_read_with_current_tenant(data):
    repository, orders, _ = data
    assert await repository.list_cases(
        orders[0].tenant_id, order_id=orders[2].id,
    ) == []


async def test_omitting_order_filter_preserves_existing_tenant_list(data):
    repository, orders, cases = data
    result = await repository.list_cases(orders[0].tenant_id)
    assert [case.id for case in result] == [cases[2].id, cases[1].id, cases[0].id]


async def test_pagination_is_applied_after_order_filter(data):
    repository, orders, cases = data
    result = await repository.list_cases(
        orders[0].tenant_id, order_id=orders[0].id, limit=1, offset=1,
    )
    assert [case.id for case in result] == [cases[0].id]


async def test_unknown_order_returns_empty_list(data):
    repository, orders, _ = data
    assert await repository.list_cases(orders[0].tenant_id, order_id=uuid.uuid4()) == []


async def test_case_detail_is_readable_by_its_tenant(data):
    repository, orders, cases = data
    result = await repository.get_by_id(orders[0].tenant_id, cases[0].id)
    assert result.id == cases[0].id
    assert result.order_id == orders[0].id


async def test_missing_and_foreign_case_details_are_indistinguishable(data):
    repository, orders, cases = data
    assert await repository.get_by_id(orders[0].tenant_id, cases[3].id) is None
    assert await repository.get_by_id(orders[0].tenant_id, uuid.uuid4()) is None
