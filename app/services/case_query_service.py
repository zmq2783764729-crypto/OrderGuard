import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.case import AnomalyCase
from app.db.models.order import Order


class CaseQueryError(LookupError):
    pass


class CaseQueryService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_order_for_case(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
    ) -> Order:
        case = await self.session.scalar(
            select(AnomalyCase).where(
                AnomalyCase.id == case_id,
                AnomalyCase.tenant_id == tenant_id,
            )
        )
        if case is None:
            raise CaseQueryError("Case不存在")

        order = await self.session.scalar(
            select(Order).where(
                Order.id == case.order_id,
                Order.tenant_id == tenant_id,
            )
        )
        if order is None:
            raise CaseQueryError("Case关联的订单不存在")

        return order