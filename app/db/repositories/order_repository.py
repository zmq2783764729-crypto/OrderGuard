import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order import Order


class OrderRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_order_no(
        self,
        tenant_id: uuid.UUID,
        order_no: str,
    ) -> Order | None:
        statement = select(Order).where(
            Order.tenant_id == tenant_id,
            Order.order_no == order_no,
        )

        return await self.session.scalar(statement)