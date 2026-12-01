import pytest
from pydantic import ValidationError

from app.agent.schemas import ActionPlan
from app.domain.enums import ActionType, AnomalyType, RiskLevel


def test_valid_action_plan_can_serialize() -> None:
    plan = ActionPlan(
        anomaly_type=AnomalyType.LOGISTICS_STALLED,
        anomaly_still_active=True,
        diagnosis="订单物流已经60小时没有更新",
        risk_level=RiskLevel.MEDIUM,
        actions=[
            {
                "action_type": ActionType.NO_ACTION,
                "reason": "等待下一次物流复查",
            }
        ],
        requires_approval=False,
    )

    result = plan.model_dump(mode="json")

    assert result["anomaly_type"] == "LOGISTICS_STALLED"
    assert result["risk_level"] == "MEDIUM"
    assert result["actions"][0]["action_type"] == "NO_ACTION"


def test_unknown_anomaly_type_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ActionPlan(
            anomaly_type="UNKNOWN",
            anomaly_still_active=True,
            diagnosis="测试未知异常",
            risk_level=RiskLevel.MEDIUM,
            requires_approval=False,
        )


def test_create_task_requires_task_type() -> None:
    with pytest.raises(
        ValidationError,
        match="创建运营任务时必须提供task_type",
    ):
        ActionPlan(
            anomaly_type=AnomalyType.LOGISTICS_STALLED,
            anomaly_still_active=True,
            diagnosis="需要创建运营任务",
            risk_level=RiskLevel.MEDIUM,
            actions=[
                {
                    "action_type": ActionType.CREATE_OPERATION_TASK,
                    "reason": "需要运营人员跟进",
                }
            ],
            requires_approval=True,
        )


def test_notification_requires_template() -> None:
    with pytest.raises(
        ValidationError,
        match="发送通知时必须提供notification_template",
    ):
        ActionPlan(
            anomaly_type=AnomalyType.LOGISTICS_STALLED,
            anomaly_still_active=True,
            diagnosis="需要通知客户",
            risk_level=RiskLevel.MEDIUM,
            actions=[
                {
                    "action_type": (
                        ActionType.SEND_CUSTOMER_NOTIFICATION
                    ),
                    "reason": "告知客户物流延迟",
                }
            ],
            requires_approval=True,
        )