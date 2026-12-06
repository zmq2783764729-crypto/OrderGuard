import json
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError

from app.conversation.memory import compact_history
from app.conversation.preferences import PreferenceInput, Preferences
from app.conversation.schemas import IntentResult
from app.services.conversation_service import ConversationService
from tests.test_conversation_sessions import setup


async def test_pronoun_uses_current_order_and_still_reads_again(setup):
    service, context, router, _, stream = setup
    cid = await service.create_conversation(context)
    await service.send_message(cid, "查 TEST-ORDER", context)
    router.recognize.return_value = IntentResult(intent="QUERY_ORDER", use_current_target=True)
    reply = await service.send_message(cid, "它现在什么状态", context)
    assert reply.reply_type == "answer"
    events = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert sum(e["event"] == "tool_start" and e["tool"] == "get_order" for e in events) == 2
    assert (await service.read_state(cid, context))["active_order_no"] == "TEST-ORDER"


async def test_empty_session_pronoun_clarifies_without_business_call(setup):
    service, context, router, _, stream = setup
    router.recognize.return_value = IntentResult(intent="QUERY_LOGISTICS", use_current_target=True)
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "它的物流呢", context)
    assert reply.reply_type == "clarification"
    assert not stream.getvalue()


async def test_pending_query_is_resumed_by_order_number_only(setup):
    service, context, router, _, _ = setup
    cid = await service.create_conversation(context)
    router.recognize.return_value = IntentResult(intent="QUERY_ORDER")
    assert (await service.send_message(cid, "查订单状态", context)).reply_type == "clarification"
    router.recognize.return_value = IntentResult(intent="CLARIFY", order_no="TEST-ORDER")
    assert (await service.send_message(cid, "TEST-ORDER", context)).reply_type == "answer"
    assert (await service.read_state(cid, context))["pending_intent"] is None


async def test_preferences_are_isolated_mutable_and_deletable(setup):
    _, context, _, _, _ = setup
    prefs = Preferences(InMemoryStore())
    other = replace(context, actor_id="TEST:other")
    await prefs.set(context, PreferenceInput(response_style="detailed"))
    assert await prefs.get(context) == {"response_style": "detailed"}
    assert await prefs.get(other) == {}
    await prefs.delete(context)
    assert await prefs.get(context) == {}
    with pytest.raises(ValidationError):
        PreferenceInput(response_style="concise", bypass_approval=True)


async def test_explicit_preference_change_does_not_call_business_agent(setup):
    service, context, router, _, stream = setup
    service.preferences = Preferences(InMemoryStore())
    router.recognize.return_value = IntentResult(intent="SET_PREFERENCE", requested_response_style="detailed")
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "以后详细回答", context)
    assert reply.reply_type == "answer"
    assert await service.preferences.get(context) == {"response_style": "detailed"}
    assert stream.getvalue() == ""


def test_compaction_keeps_complete_tool_rounds_and_bounded_request_summary():
    messages = []
    for i in range(8):
        messages.extend([
            HumanMessage(id=f"u-{i}", content=f"查询订单 {i}"),
            AIMessage(id=f"a-{i}", content="", tool_calls=[{"id": f"t-{i}", "name": "get_order", "args": {}}]),
            ToolMessage(id=f"r-{i}", tool_call_id=f"t-{i}", content="旧业务事实"),
            AIMessage(id=f"answer-{i}", content="旧状态"),
        ])
    update = compact_history({"messages": messages}, keep_turns=2, summary_chars=100)
    removed = {m.id for m in update["messages"]}
    assert removed == {m.id for m in messages[:24]}
    assert "旧业务事实" not in update["summary"]
    assert "旧状态" not in update["summary"]
    assert len(update["summary"]) <= 100


async def test_confirmation_only_requests_permission_and_binds_case(setup):
    service, context, router, model, _ = setup
    router.recognize.return_value = IntentResult(intent="INVESTIGATE_CASE", order_no="TEST-ORDER")
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "为 TEST-ORDER 生成建议", context)
    assert reply.reply_type == "confirmation_required"
    assert reply.requires_confirmation and reply.confirmation_token
    assert service.conversations.verify_confirmation(reply.confirmation_token, context, cid, model.case_id) == 1
    state = await service.read_state(cid, context)
    assert state["active_case_id"] == model.case_id
    with pytest.raises(ValueError):
        service.conversations.verify_confirmation(reply.confirmation_token, replace(context, actor_id="other"), cid, model.case_id)
    with pytest.raises(ValueError):
        service.conversations.verify_confirmation(reply.confirmation_token + "x", context, cid, model.case_id)


async def test_delete_removes_metadata_and_checkpoint(setup):
    service, context, _, _, _ = setup
    cid = await service.create_conversation(context)
    await service.send_message(cid, "查 TEST-ORDER", context)
    await service.delete_conversation(cid, context)
    from app.services.conversation_service import ConversationNotFound
    with pytest.raises(ConversationNotFound):
        await service.read_state(cid, context)
    assert await service.checkpointer.aget_tuple({"configurable": {"thread_id": str(cid)}}) is None


async def test_minimal_http_routes_use_owned_session_and_validate_preferences(setup):
    service, context, _, _, _ = setup
    service.preferences = Preferences(InMemoryStore())
    from app.main import create_app
    app = create_app()
    app.state.runtime = SimpleNamespace(assistant=service, context=context)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/v1/conversations")
        assert created.status_code == 201
        cid = created.json()["conversation_id"]
        assert (await client.post(f"/api/v1/conversations/{cid}/messages", json={"message": "查 TEST-ORDER"})).status_code == 200
        assert (await client.get(f"/api/v1/conversations/{cid}")).json()["active_order_no"] == "TEST-ORDER"
        assert (await client.put("/api/v1/me/preferences", json={"response_style": "invalid"})).status_code == 422
        assert (await client.put("/api/v1/me/preferences", json={"response_style": "detailed"})).status_code == 200
        assert (await client.get("/api/v1/me/preferences")).json() == {"response_style": "detailed"}
        assert (await client.delete(f"/api/v1/conversations/{cid}")).status_code == 204
        assert (await client.get(f"/api/v1/conversations/{cid}")).status_code == 404


async def test_production_guard_rejects_reusing_previous_order_tool_result(setup):
    service, context, _, model, _ = setup
    service.strict_evidence = True
    model.skip_second_read = True
    cid = await service.create_conversation(context)
    assert (await service.send_message(cid, "查 TEST-ORDER", context)).reply_type == "answer"
    reply = await service.send_message(cid, "再查 TEST-ORDER", context)
    assert reply.reply_type == "error"
    assert reply.sources == []


async def test_latest_logistics_is_read_again_after_database_update(setup):
    from app.db.models.logistics import LogisticsEvent
    from datetime import timedelta
    service, context, router, model, _ = setup
    model.tool_name = "get_logistics"
    router.recognize.return_value = IntentResult(intent="QUERY_LOGISTICS", order_no="TEST-ORDER")
    cid = await service.create_conversation(context)
    await service.send_message(cid, "查 TEST-ORDER 物流", context)
    async with context.session_factory() as session:
        session.add(LogisticsEvent(tenant_id=context.tenant_id, order_id=uuid.UUID(model.order_id),
            carrier="TEST", tracking_no="TEST-TRACKING", event_description="刚刚更新的物流事件",
            event_at=context.clock.now() - timedelta(hours=1)))
        await session.commit()
    router.recognize.return_value = IntentResult(intent="QUERY_LOGISTICS", use_current_target=True)
    await service.send_message(cid, "它最后什么时候更新", context)
    state = await service.read_state(cid, context)
    results = [json.loads(m.content) for m in state["messages"] if isinstance(m, ToolMessage) and m.name == "get_logistics"]
    assert results[0]["has_logistics"] is False
    assert results[-1]["last_event"] == "刚刚更新的物流事件"
    assert results[-1]["hours_since_last_event"] == 1


async def test_context_budget_stops_before_business_tools(setup, monkeypatch):
    from app.agent import factory
    service, context, _, _, stream = setup
    monkeypatch.setattr(factory, "get_settings", lambda: SimpleNamespace(model_input_token_budget=1))
    cid = await service.create_conversation(context)
    with pytest.raises(ValueError, match="上下文预算"):
        await service.send_message(cid, "查 TEST-ORDER", context)
    assert not stream.getvalue()


async def test_case_only_answer_completes_pending_choice_for_current_order(setup):
    from app.db.models.case import AnomalyCase
    from app.domain.enums import AnomalyType, CaseStatus, RiskLevel
    service, context, router, model, _ = setup
    async with context.session_factory() as session:
        session.add(AnomalyCase(tenant_id=context.tenant_id, order_id=uuid.UUID(model.order_id),
            anomaly_type=AnomalyType.LOGISTICS_STALLED, status=CaseStatus.RESOLVED,
            risk_level=RiskLevel.MEDIUM, rule_version="history", detected_at=context.clock.now()))
        await session.commit()
    cid = await service.create_conversation(context)
    await service.send_message(cid, "查 TEST-ORDER", context)
    router.recognize.return_value = IntentResult(intent="EXPLAIN_CASE", use_current_target=True)
    assert (await service.send_message(cid, "为什么异常", context)).reply_type == "clarification"
    assert (await service.read_state(cid, context))["pending_slots"]["order_no"] == "TEST-ORDER"
    router.recognize.return_value = IntentResult(intent="CLARIFY", case_id=uuid.UUID(model.case_id))
    model.tool_name = "get_case"
    reply = await service.send_message(cid, model.case_id, context)
    assert reply.reply_type == "answer"
    assert reply.target.case_id == uuid.UUID(model.case_id)


async def test_existing_plan_is_reused_and_becomes_current_target(setup, monkeypatch):
    from datetime import timedelta
    from app.db.models.case import AnomalyCase
    from app.db.repositories.plan_repository import PlanRepository
    from app.domain.enums import AnomalyType, CaseStatus
    from app.domain.plan_validator import PlanValidator
    from app.services import investigation_service
    from tests.test_plan_approval_regression import make_plan
    service, context, router, model, _ = setup
    generate = AsyncMock()
    monkeypatch.setattr(investigation_service, "run_investigation", generate)
    async with context.session_factory() as session:
        case = await session.get(AnomalyCase, uuid.UUID(model.case_id))
        case.status = CaseStatus.WAITING_APPROVAL
        plan = make_plan(next_check_at=context.clock.now() + timedelta(hours=12))
        await PlanRepository(session).save_version(context.tenant_id, case.id, plan,
            PlanValidator().validate(plan, AnomalyType.LOGISTICS_STALLED, context.clock.now()))
        await session.commit()
    router.recognize.return_value = IntentResult(intent="INVESTIGATE_CASE", order_no="TEST-ORDER")
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "为 TEST-ORDER 生成处理建议", context)
    assert reply.reply_type == "answer" and not reply.requires_confirmation
    assert any(source.type == "plan" for source in reply.sources)
    assert (await service.read_state(cid, context))["active_case_id"] == model.case_id
    generate.assert_not_awaited()


async def test_call_limit_returns_error_and_does_not_poison_next_turn(setup, monkeypatch):
    from langchain_core.outputs import ChatGeneration, ChatResult
    service, context, _, model, _ = setup
    original = type(model)._generate
    def repeat(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[{
            "name": "get_order", "id": str(uuid.uuid4()), "args": {"order_no": "TEST-ORDER"},
        }]))])
    monkeypatch.setattr(type(model), "_generate", repeat)
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "查 TEST-ORDER", context)
    assert reply.reply_type == "error" and "预算" in reply.answer
    state = await service.read_state(cid, context)
    assert not any(isinstance(m, ToolMessage) for m in state["messages"])
    monkeypatch.setattr(type(model), "_generate", original)
    assert (await service.send_message(cid, "再查 TEST-ORDER", context)).reply_type == "answer"
