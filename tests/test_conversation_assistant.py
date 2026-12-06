import json
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError
from langchain_core.messages import ToolMessage

from app.conversation import assistant
from app.conversation.schemas import ChatReplyResponse, ChatTarget, IntentResult, IntentType


@pytest.fixture
def dependencies(monkeypatch):
    router = Mock()
    router.recognize = AsyncMock()
    agent = Mock()
    agent.ainvoke = AsyncMock()
    router_factory = Mock(return_value=router)
    agent_factory = Mock(return_value=agent)
    monkeypatch.setattr(assistant, "IntentRouter", router_factory)
    monkeypatch.setattr(assistant, "build_conversation_agent", agent_factory)
    service = assistant.ConversationAssistant()
    return service, router, agent, router_factory, agent_factory


async def test_order_query_passes_original_request_and_server_context(dependencies):
    service, router, agent, _, _ = dependencies
    context = object()
    router.recognize.return_value = IntentResult(
        intent="QUERY_ORDER", order_no="DEMO-NORMAL-001",
    )
    agent.ainvoke.return_value = {"structured_response": ChatReplyResponse(
        intent="INVESTIGATE_CASE", reply_type="answer", answer="订单已发货。",
        conversation_id=uuid.uuid4(), requires_confirmation=True,
    )}
    reply = await service.reply("  查 DEMO-NORMAL-001 的状态  ", context)
    router.recognize.assert_awaited_once_with("查 DEMO-NORMAL-001 的状态")
    agent.ainvoke.assert_awaited_once_with(
        {"messages": [{"role": "user", "content": "查 DEMO-NORMAL-001 的状态"}]},
        context=context,
    )
    assert reply.intent == IntentType.QUERY_ORDER
    assert reply.conversation_id is None
    assert reply.requires_confirmation is False


@pytest.mark.parametrize("intent,expected_type", [
    (IntentResult(intent="CLARIFY", clarification_question="要查什么？"), "clarification"),
    (IntentResult(intent="QUERY_ORDER", needs_clarification=True), "clarification"),
    (IntentResult(intent="QUERY_ORDER", use_current_target=True), "clarification"),
    (IntentResult(intent="OUT_OF_SCOPE"), "answer"),
    (IntentResult(intent="INVESTIGATE_CASE"), "error"),
    (IntentResult(intent="SET_PREFERENCE", requested_response_style="concise"), "error"),
    (IntentResult(intent="QUERY_LOGISTICS", use_current_target=True), "clarification"),
    (IntentResult(intent="EXPLAIN_CASE"), "clarification"),
])
async def test_non_query_paths_do_not_invoke_conversation_agent(dependencies, intent, expected_type):
    service, router, agent, _, _ = dependencies
    router.recognize.return_value = intent
    reply = await service.reply("用户输入", object())
    assert reply.reply_type == expected_type
    assert reply.answer
    assert reply.target is None
    assert reply.sources == []
    assert reply.requires_confirmation is False
    agent.ainvoke.assert_not_awaited()


@pytest.mark.parametrize("primary,related", [
    ("QUERY_LOGISTICS", []),
    ("QUERY_ORDER", ["QUERY_LOGISTICS"]),
    ("QUERY_LOGISTICS", ["QUERY_ORDER"]),
])
async def test_logistics_and_combined_queries_reach_agent(dependencies, primary, related):
    service, router, agent, _, _ = dependencies
    router.recognize.return_value = IntentResult(
        intent=primary, related_intents=related, order_no="DEMO-STALLED-001",
    )
    agent.ainvoke.return_value = {"structured_response": ChatReplyResponse(
        intent=primary, reply_type="answer", answer="按演示时间已60小时未更新。",
    )}
    reply = await service.reply("查 DEMO-STALLED-001 的订单和物流", object())
    assert reply.intent.value == primary
    assert reply.reply_type == "answer"
    agent.ainvoke.assert_awaited_once()


async def test_invalid_input_is_rejected_before_any_model_call(dependencies):
    service, router, agent, _, _ = dependencies
    with pytest.raises(ValidationError):
        await service.reply("   ", object())
    router.recognize.assert_not_awaited()
    agent.ainvoke.assert_not_awaited()


@pytest.mark.parametrize("result", [{}, {"structured_response": {"answer": "unvalidated"}}])
async def test_missing_or_unvalidated_response_is_rejected(dependencies, result):
    service, router, agent, _, _ = dependencies
    router.recognize.return_value = IntentResult(intent="QUERY_ORDER", order_no="TEST-ORDER")
    agent.ainvoke.return_value = result
    response = await service.reply("查 TEST-ORDER", object())
    assert response.reply_type == "error"
    assert response.sources == []
    agent.ainvoke.assert_awaited_once()


@pytest.mark.parametrize("stage", ["intent", "agent"])
async def test_model_failure_propagates_instead_of_becoming_business_answer(dependencies, stage):
    service, router, agent, _, _ = dependencies
    router.recognize.return_value = IntentResult(intent="QUERY_ORDER", order_no="TEST-ORDER")
    failing_call = router.recognize if stage == "intent" else agent.ainvoke
    failing_call.side_effect = TimeoutError("model unavailable")
    with pytest.raises(TimeoutError):
        await service.reply("查 TEST-ORDER", object())


async def test_built_dependencies_are_reused_across_messages(dependencies):
    service, router, _, router_factory, agent_factory = dependencies
    router.recognize.return_value = IntentResult(intent="CLARIFY")
    await service.reply("你好", object())
    await service.reply("查订单", object())
    router_factory.assert_called_once_with()
    agent_factory.assert_called_once_with()


@pytest.mark.parametrize("primary,related", [
    ("EXPLAIN_CASE", []), ("QUERY_LOGISTICS", ["EXPLAIN_CASE"]),
])
async def test_explanation_uses_verified_target_and_actual_case_evidence(
    dependencies, monkeypatch, primary, related,
):
    service, router, agent, _, _ = dependencies
    target = ChatTarget(order_no="TEST-ORDER", order_id=uuid.uuid4(), case_id=uuid.uuid4())
    router.recognize.return_value = IntentResult(
        intent=primary, related_intents=related, order_no=target.order_no,
    )
    resolve = AsyncMock(return_value=target)
    monkeypatch.setattr(assistant, "resolve_case_target", resolve)
    sources = [{"type": "case", "id": str(target.case_id)}]
    agent.ainvoke.return_value = {
        "messages": [ToolMessage(name="get_case", tool_call_id="case-call", content=json.dumps({
            "found": True, "order_id": str(target.order_id),
            "case_id": str(target.case_id), "sources": sources,
        }))],
        "structured_response": ChatReplyResponse(
            intent=primary, reply_type="answer", answer="检测时物流未在48小时内更新。",
            sources=sources,
        ),
    }
    context = object()
    reply = await service.reply("为什么 TEST-ORDER 异常", context)
    assert reply.target == target
    assert reply.reply_type == "answer"
    resolve.assert_awaited_once()
    sent_message = agent.ainvoke.call_args.args[0]["messages"][0]["content"]
    assert str(target.case_id) in sent_message


async def test_explanation_without_real_tool_evidence_returns_error(dependencies, monkeypatch):
    service, router, agent, _, _ = dependencies
    target = ChatTarget(order_no="TEST-ORDER", order_id=uuid.uuid4(), case_id=uuid.uuid4())
    router.recognize.return_value = IntentResult(intent="EXPLAIN_CASE", order_no=target.order_no)
    monkeypatch.setattr(assistant, "resolve_case_target", AsyncMock(return_value=target))
    agent.ainvoke.return_value = {"structured_response": ChatReplyResponse(
        intent="EXPLAIN_CASE", reply_type="answer", answer="未验证的解释",
        sources=[{"type": "case", "id": str(target.case_id)}],
    )}
    reply = await service.reply("为什么 TEST-ORDER 异常", object())
    assert reply.reply_type == "error"
    assert reply.sources == []
