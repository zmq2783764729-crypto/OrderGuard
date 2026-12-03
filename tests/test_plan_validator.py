from datetime import datetime, timedelta, timezone
import pytest
from app.agent.schemas import ActionPlan
from app.domain.enums import AnomalyType
from app.domain.plan_validator import PlanValidator


def test_wrong_anomaly_type_is_rejected() -> None:
    plan = ActionPlan(
        anomaly_type="SHIPMENT_TIMEOUT",
        anomaly_still_active=True,
        diagnosis="测试计划",
        risk_level="MEDIUM",
        actions=[
            {
                "action_type": "NO_ACTION",
                "reason": "等待核实",
            }
        ],
        requires_approval=False,
    )

    result = PlanValidator().validate(
        plan=plan,
        case_anomaly_type=AnomalyType.LOGISTICS_STALLED,
        now=datetime.now(timezone.utc),
    )

    assert result.valid is False
    assert "计划异常类型与Case不一致" in result.errors

def test_unknown_notification_template_is_rejected() -> None:
    plan = ActionPlan(
        anomaly_type="LOGISTICS_STALLED",
        anomaly_still_active=True,
        diagnosis="物流停滞，需要通知客户",
        risk_level="MEDIUM",
        actions=[
            {
                "action_type": "SEND_CUSTOMER_NOTIFICATION",
                "reason": "告知客户物流延迟",
                "notification_template": "UNKNOWN_TEMPLATE",
            }
        ],
        requires_approval=True,
    )

    result = PlanValidator().validate(
        plan=plan,
        case_anomaly_type=AnomalyType.LOGISTICS_STALLED,
        now=datetime.now(timezone.utc),
    )

    assert result.valid is False
    assert "未知通知模板：UNKNOWN_TEMPLATE" in result.errors

def test_valid_plan_is_accepted() -> None:
    now = datetime.now(timezone.utc)

    plan = ActionPlan(
        anomaly_type="LOGISTICS_STALLED",
        anomaly_still_active=True,
        diagnosis="物流停滞，需要通知客户",
        risk_level="MEDIUM",
        actions=[
            {
                "action_type": "SEND_CUSTOMER_NOTIFICATION",
                "reason": "告知客户物流延迟",
                "notification_template": "LOGISTICS_DELAY_NOTICE",
            }
        ],
        requires_approval=True,
        next_check_at=now + timedelta(hours=12),
    )

    result = PlanValidator().validate(
        plan=plan,
        case_anomaly_type=AnomalyType.LOGISTICS_STALLED,
        now=now,
    )

    assert result.valid is True
    assert result.errors == []
    assert result.requires_approval is True

@pytest.mark.parametrize("allowed", [False, True])
def test_escalation_requires_server_permission(allowed: bool) -> None:
    plan = ActionPlan(
        anomaly_type="LOGISTICS_STALLED",
        anomaly_still_active=True,
        diagnosis="物流持续停滞",
        risk_level="MEDIUM",
        actions=[
            {
                "action_type": "ESCALATE_TO_HUMAN",
                "reason": "请求人工处理",
            }
        ],
        requires_approval=True,
    )

    result = PlanValidator().validate(
        plan=plan,
        case_anomaly_type=AnomalyType.LOGISTICS_STALLED,
        now=datetime.now(timezone.utc),
        escalation_allowed=allowed,
    )

    assert result.valid is allowed

    if not allowed:
        assert "当前尚未满足升级人工条件" in result.errors