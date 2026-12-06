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