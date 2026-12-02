import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.domain.detection import DetectionEvidence
from app.domain.enums import (
    AnomalyType,
    CaseStatus,
    RiskLevel,
)


class CaseResponse(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
    )

    id: uuid.UUID
    order_id: uuid.UUID
    anomaly_type: AnomalyType
    status: CaseStatus
    risk_level: RiskLevel
    rule_version: str
    detection_evidence: list[DetectionEvidence]
    detected_at: datetime
    next_check_at: datetime | None
    monitor_count: int
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime