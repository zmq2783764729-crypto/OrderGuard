from typing import NotRequired

from langchain.agents import AgentState


class ConversationState(AgentState):
    # messages 已由 AgentState 定义，
    # 包含用户消息、模型消息和工具结果。

    summary: NotRequired[str]

    # 只能保存服务端验证过的当前对象。
    active_order_id: NotRequired[str | None]
    active_order_no: NotRequired[str | None]
    active_case_id: NotRequired[str | None]

    # 保存尚未补齐的任务，例如等待用户提供订单号。
    pending_intent: NotRequired[str | None]
    pending_slots: NotRequired[dict[str, str]]


def new_conversation_state() -> ConversationState:
    return {
        "messages": [],
        "summary": "",
        "active_order_id": None,
        "active_order_no": None,
        "active_case_id": None,
        "pending_intent": None,
        "pending_slots": {},
    }