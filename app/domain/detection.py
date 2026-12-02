from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import AnomalyType, RiskLevel


class DetectionEvidence(BaseModel):
    field_name: str     #检查字段
    observed_value: str     #字段的值
    expected_condition: str     #期望的值


class DetectionResult(BaseModel):
    detected: bool      #检查结果
    anomaly_type: AnomalyType | None = None     #异常类型
    risk_level: RiskLevel | None = None
    detected_at: datetime       #何时检查的
    rule_version: str
    evidence: list[DetectionEvidence] = Field(default_factory=list)     #证据列表
