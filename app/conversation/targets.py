import json

from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from app.conversation.schemas import ChatTarget


def current_target_update(
    result: dict,
    expected_order_no: str,
) -> dict:
    """只根据本轮成功的查询工具结果更新当前对象。"""
    orders = set()
    cases = set()

    for message in result.get("messages", []):
        if not isinstance(message, ToolMessage):
            continue

        if message.name not in {
            "get_order",
            "get_logistics",
            "get_case",
        }:
            continue

        if message.status == "error":
            continue

        if not isinstance(message.content, str):
            continue

        try:
            payload = json.loads(message.content)
        except json.JSONDecodeError:
            continue

        if not isinstance(payload, dict):
            continue

        if payload.get("found") is not True:
            continue

        if payload.get("order_no") != expected_order_no:
            continue

        try:
            target = ChatTarget.model_validate({
                "order_no": payload.get("order_no"),
                "order_id": payload.get("order_id"),
                "case_id": (
                    payload.get("case_id")
                    if message.name == "get_case"
                    else None
                ),
            })
        except ValidationError:
            continue

        sources = payload.get("sources")
        if not isinstance(sources, list):
            continue

        # 工具返回的对象标识必须有对应来源。
        if {
            "type": "order",
            "id": str(target.order_id),
        } not in sources:
            continue

        orders.add((
            str(target.order_id),
            target.order_no,
        ))

        if (
            message.name == "get_case"
            and target.case_id is not None
            and {
                "type": "case",
                "id": str(target.case_id),
            } in sources
        ):
            cases.add(str(target.case_id))

    # 没有可靠结果，不建立新的当前对象。
    if not orders:
        return {}

    # 工具结果相互冲突时，清空对象，避免错误关联。
    if len(orders) != 1:
        return {
            "active_order_id": None,
            "active_order_no": None,
            "active_case_id": None,
        }

    order_id, order_no = next(iter(orders))

    same_order = (
        result.get("active_order_id") == order_id
        and result.get("active_order_no") == order_no
    )

    case_id = (
        result.get("active_case_id")
        if same_order
        else None
    )

    if len(cases) == 1:
        case_id = next(iter(cases))
    elif len(cases) > 1:
        # 读过多个 Case，不代表用户选择了其中一个。
        case_id = None

    return {
        "active_order_id": order_id,
        "active_order_no": order_no,
        "active_case_id": case_id,
    }