from app.agent.schemas import ProposedAction
from app.domain.enums import ActionType


class DemoActionDispatcher:
    async def execute(
        self,
        action: ProposedAction,
        idempotency_key: str,
    ) -> dict:
        result = {
            "simulated": True,
            "action_type": action.action_type.value,
            "idempotency_key": idempotency_key,
        }

        if action.action_type == ActionType.CREATE_OPERATION_TASK:
            return {
                **result,
                "task_type": action.task_type,
                "message": "已模拟创建运营任务",
            }

        if action.action_type == ActionType.SEND_CUSTOMER_NOTIFICATION:
            return {
                **result,
                "template_code": action.notification_template,
                "message": "已模拟发送客户通知",
            }

        if action.action_type == ActionType.ESCALATE_TO_HUMAN:
            return {
                **result,
                "reason": action.reason,
                "message": "已模拟升级人工",
            }

        if action.action_type == ActionType.NO_ACTION:
            return {
                **result,
                "message": "无需执行动作",
            }

        raise ValueError(f"不支持的动作：{action.action_type}")