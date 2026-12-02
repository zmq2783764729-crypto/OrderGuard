import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert

from app.db.models.case import AnomalyCase
from app.domain.enums import CaseStatus
from app.core.clock import Clock
from app.db.models.logistics import LogisticsEvent
from app.db.models.order import Order
from app.domain.detection import DetectionResult
from app.domain.rules import AnomalyRuleEngine, OrderSnapshot


class OrderNotFoundError(LookupError):
    pass


class DetectionService:
    def __init__(
        self,
        session: AsyncSession,
        rule_engine: AnomalyRuleEngine,
        clock: Clock,
    ):
        self.session = session
        self.rule_engine = rule_engine
        self.clock = clock

    async def evaluate_order(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> list[DetectionResult]:
        snapshot = await self._load_snapshot(
            tenant_id=tenant_id,
            order_id=order_id,
        )

        return self.rule_engine.detect_all(
            snapshot=snapshot,
            now=self.clock.now(),
        )

    async def scan_order(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> list[AnomalyCase]:
        results = await self.evaluate_order(
            tenant_id=tenant_id,
            order_id=order_id,
        )

        cases: list[AnomalyCase] = []

        for result in results:
            if (
                result.anomaly_type is None
                or result.risk_level is None
            ):
                continue

            case_id = uuid.uuid4()

            statement = (
                insert(AnomalyCase)
                .values(
                    id=case_id,
                    tenant_id=tenant_id,
                    order_id=order_id,
                    anomaly_type=result.anomaly_type,
                    status=CaseStatus.DETECTED,
                    risk_level=result.risk_level,
                    rule_version=result.rule_version,
                    detection_evidence=[
                        evidence.model_dump(mode="json")
                        for evidence in result.evidence
                    ],
                    detected_at=result.detected_at,
                    retry_count=0,
                    monitor_count=0,
                    version=1,
                )
                .on_conflict_do_nothing()
                .returning(AnomalyCase.id)
            )

            inserted_case_id = await self.session.scalar(
                statement
            )

            if inserted_case_id is not None:
                case = await self.session.get(
                    AnomalyCase,
                    inserted_case_id,
                )
            else:
                case = await self._find_active_case(
                    tenant_id=tenant_id,
                    order_id=order_id,
                    anomaly_type=result.anomaly_type,
                )

            if case is not None:
                cases.append(case)

        await self.session.commit()
        return cases

    async def _load_snapshot(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> OrderSnapshot:
        order = await self.session.scalar(
            select(Order).where(
                Order.tenant_id == tenant_id,
                Order.id == order_id,
            )
        )

        if order is None:
            raise OrderNotFoundError(
                f"订单不存在：{order_id}"
            )

        last_logistics_event_at = await self.session.scalar(
            select(LogisticsEvent.event_at)
            .where(
                LogisticsEvent.tenant_id == tenant_id,
                LogisticsEvent.order_id == order_id,
            )
            .order_by(LogisticsEvent.event_at.desc())
            .limit(1)
        )

        return OrderSnapshot(
            order_id=str(order.id),
            status=order.status,
            paid_at=order.paid_at,
            shipped_at=order.shipped_at,
            last_logistics_event_at=(
                last_logistics_event_at
            ),
            has_stock_shortage=False,
        )

    async def _find_active_case(
        self,
        tenant_id: uuid.UUID,
        order_id: uuid.UUID,
        anomaly_type,
    ) -> AnomalyCase | None:
        return await self.session.scalar(
            select(AnomalyCase).where(
                AnomalyCase.tenant_id == tenant_id,
                AnomalyCase.order_id == order_id,
                AnomalyCase.anomaly_type == anomaly_type,
                AnomalyCase.status.not_in(
                    [
                        CaseStatus.RESOLVED,
                        CaseStatus.CANCELLED,
                    ]
                ),
            )
        )