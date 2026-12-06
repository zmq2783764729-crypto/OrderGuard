import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.db.models.case import AnomalyCase
from app.db.models.order import Order
from app.db.repositories.order_repository import OrderRepository


@pytest.fixture
async def orders():
    engine = create_async_engine(get_settings().database_url)
    tenant_a, tenant_b = uuid.uuid4(), uuid.uuid4()
    order_no = f"TEST-{uuid.uuid4().hex}"
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    first = Order(
                        tenant_id=tenant_a, order_no=order_no,
                        status="SHIPPED", total_amount=Decimal("100.00"),
                    )
                    second = Order(
                        tenant_id=tenant_b, order_no=order_no,
                        status="PAID", total_amount=Decimal("200.00"),
                    )
                    session.add_all([first, second])
                    await session.flush()
                    yield session, first, second
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()


async def test_order_without_case_is_queryable_without_creating_case(orders):
    session, first, _ = orders
    result = await OrderRepository(session).get_by_order_no(first.tenant_id, first.order_no)
    assert result.id == first.id
    assert result.status == "SHIPPED"
    assert result.total_amount == Decimal("100.00")
    assert await session.scalar(
        select(func.count()).select_from(AnomalyCase).where(AnomalyCase.order_id == first.id)
    ) == 0


async def test_same_order_number_is_scoped_to_tenant(orders):
    session, first, second = orders
    repository = OrderRepository(session)
    result_a = await repository.get_by_order_no(first.tenant_id, first.order_no)
    result_b = await repository.get_by_order_no(second.tenant_id, second.order_no)
    assert result_a.id == first.id
    assert result_b.id == second.id
    assert result_a.total_amount != result_b.total_amount


async def test_unrelated_tenant_cannot_read_existing_order(orders):
    session, first, _ = orders
    assert await OrderRepository(session).get_by_order_no(uuid.uuid4(), first.order_no) is None


async def test_missing_order_returns_none(orders):
    session, first, _ = orders
    assert await OrderRepository(session).get_by_order_no(first.tenant_id, "NOT-FOUND") is None


async def test_sql_looking_order_number_is_treated_as_data(orders):
    session, first, _ = orders
    assert await OrderRepository(session).get_by_order_no(
        first.tenant_id, "' OR 1=1 --",
    ) is None
