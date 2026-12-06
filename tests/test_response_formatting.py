import json
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.agent import factory
from app.conversation import assistant, formatting
from app.conversation.schemas import ChatReplyResponse, ChatTarget, IntentResult


@pytest.fixture
def data(monkeypatch):
    target = ChatTarget(order_no="TEST-ORDER", order_id=uuid.uuid4(), case_id=uuid.uuid4())
    intent = IntentResult(intent="EXPLAIN_CASE", order_no=target.order_no)
    sources = [{"type": "case", "id": str(target.case_id)}]
    payload = {
        "found": True, "order_no": target.order_no, "order_id": str(target.order_id),
        "case_id": str(target.case_id), "hours_without_update_at_detection": 60.0,
        "sources": sources,
    }
    result = {"messages": [
        ToolMessage(name="get_case", tool_call_id="case-call", content=json.dumps(payload)),
        AIMessage(content="PRIVATE UNVERIFIED DRAFT: 36 hours"),
    ]}
    reply = ChatReplyResponse(
        intent="EXPLAIN_CASE", reply_type="answer", answer="检测时60小时未更新。",
        target=target, sources=sources,
    )
    formatter = Mock()
    formatter.ainvoke = AsyncMock(return_value=reply)
    constructor = Mock(return_value=formatter)
    monkeypatch.setattr(formatting, "build_chat_response_formatter", constructor)
    return target, intent, result, reply, formatter, constructor


async def test_repair_uses_only_actual_tool_results_not_model_draft(data):
    target, intent, result, _, formatter, constructor = data
    reply = await formatting.repair_chat_response(
        result=result, message="为什么 TEST-ORDER 异常", intent=intent, target=target,
    )
    assert reply.reply_type == "answer"
    assert reply.target == target
    constructor.assert_called_once_with()
    formatter.ainvoke.assert_awaited_once()
    messages = formatter.ainvoke.call_args.args[0]
    supplied = json.loads(messages[1]["content"])
    assert supplied["tool_results"][0]["result"]["hours_without_update_at_detection"] == 60.0
    assert supplied["verified_target"]["case_id"] == str(target.case_id)
    assert "PRIVATE UNVERIFIED DRAFT" not in json.dumps(messages)
    assert "context" not in formatter.ainvoke.call_args.kwargs


@pytest.mark.parametrize("bad_messages", [
    [], [AIMessage(content="文本而已")],
    [ToolMessage(name="get_case", tool_call_id="bad", content="not json")],
    [ToolMessage(name="get_case", tool_call_id="bad", status="error", content='{"found":true}')],
    [ToolMessage(name="unregistered_tool", tool_call_id="bad", content='{"found":true}')],
])
async def test_no_repair_call_without_usable_tool_facts(data, bad_messages):
    target, intent, _, _, formatter, constructor = data
    reply = await formatting.repair_chat_response(
        result={"messages": bad_messages}, message="解释", intent=intent, target=target,
    )
    assert reply.reply_type == "error"
    constructor.assert_not_called()
    formatter.ainvoke.assert_not_awaited()


async def test_not_found_can_be_returned_without_model_repair(data):
    target, intent, _, _, formatter, _ = data
    reply = await formatting.repair_chat_response(
        result={"messages": [ToolMessage(name="get_case", tool_call_id="missing",
                                         content='{"found":false,"sources":[]}')]},
        message="解释", intent=intent, target=target,
    )
    assert reply.reply_type == "answer"
    assert reply.sources == []
    assert reply.target is None
    formatter.ainvoke.assert_not_awaited()


@pytest.mark.parametrize("reason", ["wrong_order", "wrong_case"])
async def test_other_object_facts_cannot_feed_formatter(data, reason):
    target, intent, result, _, formatter, _ = data
    payload = json.loads(result["messages"][0].content)
    payload["order_no" if reason == "wrong_order" else "case_id"] = "ANOTHER-OBJECT"
    result["messages"][0].content = json.dumps(payload)
    reply = await formatting.repair_chat_response(
        result=result, message="解释", intent=intent, target=target,
    )
    assert reply.reply_type == "error"
    formatter.ainvoke.assert_not_awaited()


@pytest.mark.parametrize("failure", [TimeoutError("PRIVATE KEY"), ValueError("PRIVATE OUTPUT"), None])
async def test_one_failed_format_call_returns_error_without_retry(data, failure):
    target, intent, result, _, formatter, _ = data
    if failure is None:
        formatter.ainvoke.return_value = None
    else:
        formatter.ainvoke.side_effect = failure
    reply = await formatting.repair_chat_response(
        result=result, message="解释", intent=intent, target=target,
    )
    assert reply.reply_type == "error"
    assert "PRIVATE" not in reply.answer
    formatter.ainvoke.assert_awaited_once()


@pytest.mark.parametrize("bad_field", ["source", "order", "case", "empty_sources", "confirmation"])
async def test_repaired_output_cannot_fabricate_sources_or_target(data, bad_field):
    target, intent, result, reply, formatter, _ = data
    changes = {}
    if bad_field == "source":
        changes["sources"] = [{"type": "case", "id": str(uuid.uuid4())}]
    elif bad_field == "order":
        changes["target"] = {**target.model_dump(), "order_id": uuid.uuid4()}
    elif bad_field == "case":
        changes["target"] = {**target.model_dump(), "case_id": uuid.uuid4()}
    elif bad_field == "empty_sources":
        changes["sources"] = []
    else:
        changes["reply_type"] = "confirmation_required"
    formatter.ainvoke.return_value = ChatReplyResponse.model_validate({**reply.model_dump(), **changes})
    repaired = await formatting.repair_chat_response(
        result=result, message="解释", intent=intent, target=target,
    )
    assert repaired.reply_type == "error"
    assert repaired.sources == []


def test_formatter_factory_binds_only_response_schema_with_no_retries(monkeypatch):
    model = Mock()
    build = Mock(return_value=model)
    monkeypatch.setattr(factory, "build_model", build)
    factory.build_chat_response_formatter()
    build.assert_called_once_with(max_retries=0)
    model.with_structured_output.assert_called_once_with(
        ChatReplyResponse, method="function_calling",
    )


async def test_assistant_repairs_once_without_rerunning_agent_and_keeps_evidence_check(data, monkeypatch):
    target, intent, result, _, formatter, _ = data
    router = Mock()
    router.recognize = AsyncMock(return_value=intent)
    agent = Mock()
    agent.ainvoke = AsyncMock(return_value=result)
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    monkeypatch.setattr(assistant, "build_conversation_agent", lambda: agent)
    monkeypatch.setattr(assistant, "resolve_case_target", AsyncMock(return_value=target))
    response = await assistant.ConversationAssistant().reply("为什么 TEST-ORDER 异常", object())
    assert response.reply_type == "answer"
    assert response.target == target
    agent.ainvoke.assert_awaited_once()
    formatter.ainvoke.assert_awaited_once()


async def test_formatter_cannot_replace_required_case_read(data, monkeypatch):
    target, intent, result, reply, formatter, _ = data
    # A policy result may cite the Case but is not a read of detection evidence.
    result["messages"][0].name = "get_operation_policy"
    router = Mock()
    router.recognize = AsyncMock(return_value=intent)
    agent = Mock()
    agent.ainvoke = AsyncMock(return_value=result)
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    monkeypatch.setattr(assistant, "build_conversation_agent", lambda: agent)
    monkeypatch.setattr(assistant, "resolve_case_target", AsyncMock(return_value=target))
    response = await assistant.ConversationAssistant().reply("为什么 TEST-ORDER 异常", object())
    assert response.reply_type == "error"
    assert response.sources == []
    formatter.ainvoke.assert_awaited_once()
