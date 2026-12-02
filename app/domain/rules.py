from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.detection import DetectionEvidence, DetectionResult
from app.domain.enums import AnomalyType, RiskLevel


@dataclass(frozen=True)
class OrderSnapshot:        #执行检测时看到的订单状态快照
    order_id: str
    status: str
    paid_at: datetime | None        #付款时间
    shipped_at: datetime | None     #发货时间
    last_logistics_event_at: datetime | None        #最新物流事件的时间
    has_stock_shortage: bool        #是否缺货


class AnomalyRuleEngine:
    RULE_VERSION = "2026-11-v1"

    def __init__(
        self,
        logistics_stalled_hours: int,
    ):
        self.logistics_stalled = timedelta(hours=logistics_stalled_hours)

    def detect_all(
        self,
        snapshot: OrderSnapshot,
        now: datetime,
    ) -> list[DetectionResult]:
        results = [
            self._detect_logistics_stalled(snapshot, now),
        ]
        return [result for result in results if result.detected]

    def _detect_logistics_stalled(
        self,
        snapshot: OrderSnapshot,
        now: datetime,
    ) -> DetectionResult:
        detected = (
            snapshot.status == "SHIPPED"
            and snapshot.last_logistics_event_at is not None
            and now - snapshot.last_logistics_event_at >= self.logistics_stalled
        )

        evidence = []
        if detected:
            evidence.append(
                DetectionEvidence(
                    field_name="last_logistics_event_at",
                    observed_value=snapshot.last_logistics_event_at.isoformat(),
                    expected_condition=(
                        f"物流轨迹应在{self.logistics_stalled.total_seconds() / 3600:.0f}小时内更新"
                    ),
                )
            )

        return DetectionResult(
            detected=detected,
            anomaly_type=(AnomalyType.LOGISTICS_STALLED if detected else None),
            risk_level=(RiskLevel.MEDIUM if detected else None),
            detected_at=now,
            rule_version=self.RULE_VERSION,
            evidence=evidence,
        )
