import uuid

from datetime import datetime
from app.db.repositories.order_repository import OrderRepository
from app.db.models.logistics import LogisticsEvent

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.case import AnomalyCase
from app.db.models.order import Order


class CaseQueryError(LookupError):
    pass


class CaseQueryService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_case(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
    ) -> AnomalyCase:
        case = await self.session.scalar(
            select(AnomalyCase).where(
                AnomalyCase.id == case_id,
                AnomalyCase.tenant_id == tenant_id,
            )
        )

        if case is None:
            raise CaseQueryError("Case不存在")
        return  case


    async def get_logistics_for_case(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
        now: datetime,
    ) -> dict:
        order = await self.get_order_for_case(
            tenant_id=tenant_id,
            case_id=case_id,
        )

        return await self._get_latest_logistics(
            tenant_id=tenant_id,
            order_id=order.id,
            now=now,
        )

    async def get_logistics_by_order_no(
        self,
        tenant_id: uuid.UUID,
        order_no: str,
        now: datetime,
    ) -> dict:
        order = await OrderRepository(
            self.session
        ).get_by_order_no(
            tenant_id=tenant_id,
            order_no=order_no,
        )

        if order is None:
            raise CaseQueryError("订单不存在")

        logistics = await self._get_latest_logistics(
            tenant_id=tenant_id,
            order_id=order.id,
            now=now,
        )

        return {
            **logistics,
            "order_id": str(order.id),
            "order_no": order.order_no,
            "queried_at": now.isoformat(),
        }

    async def _get_latest_logistics(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        now: datetime,
    ) -> dict:

        event = await self.session.scalar(
            select(LogisticsEvent)
            .where(
                LogisticsEvent.tenant_id == tenant_id,
                LogisticsEvent.order_id == order_id,
            )
            .order_by(
                LogisticsEvent.event_at.desc(),
                LogisticsEvent.id.desc(),
            )
            .limit(1)
        )

        if event is None:
            return {
                "event_id": None,
                "carrier": None,
                "tracking_no_masked": None,
                "last_event": None,
                "last_event_at": None,
                "hours_since_last_event": None,
            }

        tracking_no_masked = (
            "****" + event.tracking_no[-4:]
            if len(event.tracking_no) > 4
            else "****"
        )

        hours_since_last_event = (
            now - event.event_at
        ).total_seconds() / 3600

        return {
            "event_id": str(event.id),
            "carrier": event.carrier,
            "tracking_no_masked": tracking_no_masked,
            "last_event": event.event_description,
            "last_event_at": event.event_at.isoformat(),
            "hours_since_last_event": round(
                hours_since_last_event,
                2,
            ),
        }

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
