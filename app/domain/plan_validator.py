from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.agent.schemas import ActionPlan
from app.domain.enums import ActionType, AnomalyType, RiskLevel
from app.domain.policies import OPERATION_POLICIES


@dataclass
class PlanValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    requires_approval: bool = True


class PlanValidator:
    def validate(
        self,
        plan: ActionPlan,
        case_anomaly_type: AnomalyType,
        now: datetime,
        escalation_allowed: bool = False,
    ) -> PlanValidationResult:
        errors: list[str] = []
        if not escalation_allowed and any(
            action.action_type == ActionType.ESCALATE_TO_HUMAN
            for action in plan.actions
        ):
            errors.append("当前尚未满足升级人工条件")

        if plan.anomaly_type != case_anomaly_type:
            errors.append("计划异常类型与Case不一致")

        policy = OPERATION_POLICIES.get(case_anomaly_type)

        if policy is None:
            errors.append("当前异常没有配置运营政策")
        else:
            for action in plan.actions:
                if action.action_type.value not in policy["allowed_actions"]:
                    errors.append(
                        f"政策不允许动作：{action.action_type.value}"
                    )

                if action.action_type == ActionType.CREATE_OPERATION_TASK:
                    if action.task_type not in policy.get("task_types", {}):
                        errors.append(
                            f"未知运营任务类型：{action.task_type}"
                        )

                if (
                    action.action_type
                    == ActionType.SEND_CUSTOMER_NOTIFICATION
                ):
                    if action.notification_template not in policy.get(
                        "notification_templates", {}
                    ):
                        errors.append(
                            "未知通知模板："
                            f"{action.notification_template}"
                        )

        if (
            plan.anomaly_still_active
            and not plan.actions
            and not plan.missing_information
        ):
            errors.append("异常仍存在时必须提供动作或说明缺失信息")

        if not plan.anomaly_still_active and plan.actions:
            errors.append("异常已恢复时不应继续安排动作")

        if plan.next_check_at is not None:
            check_at = plan.next_check_at

            if check_at.utcoffset() is None:
                errors.append("复查时间必须包含时区")
            elif not (
                now + timedelta(minutes=10)
                <= check_at
                <= now + timedelta(days=7)
            ):
                errors.append("复查时间必须在10分钟后至7天内")

        has_real_action = any(
            action.action_type != ActionType.NO_ACTION
            for action in plan.actions
        )

        requires_approval = (
            plan.requires_approval
            or plan.risk_level == RiskLevel.HIGH
            or has_real_action
        )

        if requires_approval and not plan.requires_approval:
            errors.append("当前计划必须要求人工审批")

        return PlanValidationResult(
            valid=not errors,
            errors=errors,
            requires_approval=requires_approval,
        )