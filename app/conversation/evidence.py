import json

from langchain_core.messages import ToolMessage

from app.conversation.schemas import ChatReplyResponse, ChatTarget


class EvidenceMismatchError(ValueError):
    pass


def validate_explanation_sources(
    result: dict,
    response: ChatReplyResponse,
    target: ChatTarget,
) -> None:
    allowed_sources = set()
    case_was_read = False

    readable_tools = {
        "get_order",
        "get_logistics",
        "get_case",
        "get_operation_policy",
        "get_latest_plan",
    }

    for message in result.get("messages", []):
        if not isinstance(message, ToolMessage):
            continue
        if message.name not in readable_tools:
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
        if payload.get("order_id") != str(target.order_id):
            continue
        if payload.get("case_id") not in (
            None,
            str(target.case_id),
        ):
            continue

        if (
            message.name == "get_case"
            and payload.get("case_id") == str(target.case_id)
        ):
            case_was_read = True

        sources = payload.get("sources", [])
        if not isinstance(sources, list):
            continue

        for source in sources:
            if not isinstance(source, dict):
                continue

            source_type = source.get("type")
            source_id = source.get("id")

            if not isinstance(source_type, str):
                continue
            if not isinstance(source_id, str):
                continue

            if (
                source_type == "case"
                and source_id != str(target.case_id)
            ):
                continue

            allowed_sources.add((source_type, source_id))

    cited_sources = {
        (source.type, source.id)
        for source in response.sources
    }

    if not cited_sources.issubset(allowed_sources):
        raise EvidenceMismatchError("引用未匹配本次工具结果")

    if response.reply_type == "answer":
        if (
            not case_was_read
            or ("case", str(target.case_id)) not in cited_sources
        ):
            raise EvidenceMismatchError("解释缺少 Case 证据")

    if response.target is not None:
        if (
            response.target.order_id != target.order_id
            or response.target.order_no != target.order_no
            or response.target.case_id not in (None, target.case_id)
        ):
            raise EvidenceMismatchError("回答对象与已验证对象不一致")


def validate_fresh_reply(result, response, intent):
    """Production guard: historical messages never satisfy this turn's reads."""
    tools = set()
    allowed = set()
    orders = set()
    not_found = False
    readable = {"get_order", "get_logistics", "get_case", "list_cases", "get_operation_policy", "get_latest_plan"}
    for message in result.get("messages", []):
        if not isinstance(message, ToolMessage) or message.name not in readable or message.status == "error" or not isinstance(message.content, str):
            continue
        try:
            data = json.loads(message.content)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("found") is False:
            not_found = True
            continue
        if data.get("found") is not True or data.get("order_no") != intent.order_no:
            continue
        tools.add(message.name)
        orders.add((data.get("order_id"), data.get("order_no")))
        for source in data.get("sources", []):
            if isinstance(source, dict):
                allowed.add((source.get("type"), source.get("id")))
    if not tools and not_found and not response.sources and response.target is None:
        return "not_found"
    required = {"QUERY_ORDER": "get_order", "QUERY_LOGISTICS": "get_logistics", "EXPLAIN_CASE": "get_case"}
    intents = {intent.intent.value, *intent.related_intents}
    if any(required.get(item) not in tools for item in intents):
        raise EvidenceMismatchError("缺少本轮必要查询")
    cited = {(source.type, source.id) for source in response.sources}
    if not cited or not cited.issubset(allowed):
        raise EvidenceMismatchError("来源不属于本轮查询")
    if response.target is not None and (
        (str(response.target.order_id), response.target.order_no) not in orders
        or (response.target.case_id is not None and ("case", str(response.target.case_id)) not in allowed)
    ):
        raise EvidenceMismatchError("对象不属于本轮查询")
