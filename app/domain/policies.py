from app.domain.enums import ActionType, AnomalyType


OPERATION_POLICIES = {
    AnomalyType.LOGISTICS_STALLED: {
        "policy_id": "LOGISTICS-STALLED-001",
        "title": "物流停滞处理政策",
        "version": "2026-11-v1",
        "content": (
            "先查询订单和最新物流，核实异常是否仍然存在。"
            "物流仍停滞时，可建议通知客户或创建运营跟进任务；"
            "真实动作需要人工审批。"
            "执行后按服务端配置安排复查；"
            "多次复查仍未恢复时升级人工处理。"
            "物流已恢复时，不再发送延迟通知。"
            "不得建议退款、赔付或取消订单。"
        ),
        "allowed_actions": [
            ActionType.CREATE_OPERATION_TASK.value,
            ActionType.SEND_CUSTOMER_NOTIFICATION.value,
            ActionType.ESCALATE_TO_HUMAN.value,
            ActionType.NO_ACTION.value,
        ],
    },
}