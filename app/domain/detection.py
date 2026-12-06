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

def calculate_detection_stall_hours(
    detected_at: datetime,
    evidence: list[dict],
) -> float | None:
    """根据检测时间和历史证据计算未更新时间。"""
    if detected_at.utcoffset() is None:
        return None

    matching = [
        item
        for item in evidence
        if isinstance(item, dict)
        and item.get("field_name") == "last_logistics_event_at"
    ]

    # 缺失或存在多个候选时，不猜测使用哪条。
    if len(matching) != 1:
        return None

    value = matching[0].get("observed_value")
    if not isinstance(value, str):
        return None

    try:
        last_event_at = datetime.fromisoformat(value)
    except ValueError:
        return None

    if last_event_at.utcoffset() is None:
        return None

    seconds = (detected_at - last_event_at).total_seconds()

    if seconds < 0:
        return None

    return seconds / 3600