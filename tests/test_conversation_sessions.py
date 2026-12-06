import io
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import factory
from app.conversation import assistant, formatting
from app.conversation.context import ChatContext
from app.conversation.memory import build_checkpointer
from app.conversation.schemas import ChatReplyResponse, IntentResult
from app.conversation.tracing import ToolTraceHandler
from app.core.clock import FixedClock
from app.core.config import get_settings
from app.db.models.case import AnomalyCase
from app.db.models.order import Order
from app.domain.enums import AnomalyType, CaseStatus, RiskLevel
from app.services.conversation_service import ConversationNotFound


NOW = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)


class SessionModel(BaseChatModel):
    order_id: str
    case_id: str
    tool_name: str = "get_order"
    skip_second_read: bool = False
    plain_final: bool = False

    @property
    def _llm_type(self):
        return "offline-session-check"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        humans = [message for message in messages if isinstance(message, HumanMessage)]
        last_user_index = max(index for index, message in enumerate(messages) if isinstance(message, HumanMessage))
        current_messages = messages[last_user_index + 1:]
        has_result = any(isinstance(message, ToolMessage) and message.name == self.tool_name for message in current_messages)
        if not has_result and not (self.skip_second_read and len(humans) > 1):
            arguments = {"order_no": "TEST-ORDER"}
            if self.tool_name == "get_case":
                arguments["case_id"] = self.case_id
            message = AIMessage(content="", tool_calls=[{
                "name": self.tool_name, "id": str(uuid.uuid4()), "args": arguments,
            }])
        elif self.plain_final:
            message = AIMessage(content="未按结构化协议收尾的普通文本")
        else:
            sources = [{"type": "order", "id": self.order_id}]
            target = {"order_no": "TEST-ORDER", "order_id": self.order_id}
            if self.tool_name == "get_case":
                sources.append({"type": "case", "id": self.case_id})
                target["case_id"] = self.case_id
            message = AIMessage(content="", tool_calls=[{
                "name": "ChatReplyResponse", "id": str(uuid.uuid4()), "args": {
                    "intent": "EXPLAIN_CASE" if self.tool_name == "get_case" else "QUERY_ORDER",
                    "reply_type": "answer", "answer": " | ".join(message.content for message in humans),
                    "target": target, "sources": sources,
                },
            }])
        return ChatResult(generations=[ChatGeneration(message=message)])


@pytest.fixture
async def setup(monkeypatch):
    engine = create_async_engine(get_settings().database_url)
    tenant_id, order_id, case_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    model = SessionModel(order_id=str(order_id), case_id=str(case_id))
    monkeypatch.setattr(factory, "build_model", lambda: model)
    router = Mock()
    router.recognize = AsyncMock(return_value=IntentResult(intent="QUERY_ORDER", order_no="TEST-ORDER"))
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                sessions = async_sessionmaker(bind=connection, expire_on_commit=False,
                                             join_transaction_mode="create_savepoint")
                async with sessions() as session:
                    session.add(Order(id=order_id, tenant_id=tenant_id, order_no="TEST-ORDER",
                                      status="SHIPPED", total_amount=Decimal("100.00")))
                    await session.flush()
                    session.add(AnomalyCase(
                        id=case_id, tenant_id=tenant_id, order_id=order_id,
                        anomaly_type=AnomalyType.LOGISTICS_STALLED, status=CaseStatus.DETECTED,
                        risk_level=RiskLevel.MEDIUM, rule_version="test-v1", detected_at=NOW,
                        detection_evidence=[],
                    ))
                    await session.commit()
                context = ChatContext(tenant_id=tenant_id, actor_id="TEST:owner",
                                      session_factory=sessions, clock=FixedClock(NOW))
                stream = io.StringIO()
                service = assistant.ConversationAssistant(
                    checkpointer=build_checkpointer(), callbacks=[ToolTraceHandler(stream=stream)],
                )
                yield service, context, router, model, stream
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_create_read_and_two_turns_reach_same_checkpoint(setup):
    service, context, _, _, _ = setup
    conversation_id = await service.create_conversation(context)
    assert await service.read_state(conversation_id, context) == {}
    first = await service.send_message(conversation_id, "查 TEST-ORDER 状态", context)
    second = await service.send_message(conversation_id, "再查 TEST-ORDER 金额", context)
    assert first.conversation_id == second.conversation_id == conversation_id
    assert "查 TEST-ORDER 状态" in second.answer
    assert "再查 TEST-ORDER 金额" in second.answer
    state = await service.read_state(conversation_id, context)
    messages = state["messages"]
    assert state["active_order_id"] == str(first.target.order_id)
    assert state["active_order_no"] == "TEST-ORDER"
    assert state["active_case_id"] is None
    assert len([message for message in messages if isinstance(message, HumanMessage)]) == 2
    assert len([message for message in messages if isinstance(message, ToolMessage) and message.name == "get_order"]) == 2
    assert messages[-1].content == second.answer
    assert messages[-1].id.startswith("answer-")


async def test_new_session_does_not_reuse_other_session_history(setup):
    service, context, _, _, _ = setup
    first_id = await service.create_conversation(context)
    await service.send_message(first_id, "第一会话查 TEST-ORDER", context)
    second_id = await service.create_conversation(context)
    reply = await service.send_message(second_id, "第二会话查 TEST-ORDER", context)
    assert "第一会话" not in reply.answer


@pytest.mark.parametrize("identity", ["tenant", "actor"])
async def test_foreign_identity_cannot_read_or_send_before_model_call(setup, identity):
    service, context, router, _, _ = setup
    conversation_id = await service.create_conversation(context)
    other = ChatContext(
        tenant_id=uuid.uuid4() if identity == "tenant" else context.tenant_id,
        actor_id="TEST:other" if identity == "actor" else context.actor_id,
        session_factory=context.session_factory, clock=context.clock,
    )
    with pytest.raises(ConversationNotFound):
        await service.read_state(conversation_id, other)
    with pytest.raises(ConversationNotFound):
        await service.send_message(conversation_id, "查 TEST-ORDER", other)
    router.recognize.assert_not_awaited()


async def test_early_clarification_is_saved_without_running_model(setup):
    service, context, router, _, stream = setup
    router.recognize.return_value = IntentResult(intent="CLARIFY", clarification_question="请提供订单号。")
    conversation_id = await service.create_conversation(context)
    reply = await service.send_message(conversation_id, "查一下", context)
    state = await service.read_state(conversation_id, context)
    assert reply.reply_type == "clarification"
    assert [message.content for message in state["messages"]] == ["查一下", "请提供订单号。"]
    assert stream.getvalue() == ""


async def test_previous_turn_case_evidence_cannot_validate_new_answer(setup):
    service, context, router, model, _ = setup
    model.tool_name = "get_case"
    model.skip_second_read = True
    router.recognize.return_value = IntentResult(intent="EXPLAIN_CASE", order_no="TEST-ORDER")
    conversation_id = await service.create_conversation(context)
    first = await service.send_message(conversation_id, "解释 TEST-ORDER", context)
    assert first.reply_type == "answer"
    assert (await service.read_state(conversation_id, context))["active_case_id"] == model.case_id
    second = await service.send_message(conversation_id, "再解释 TEST-ORDER", context)
    assert second.reply_type == "error"
    assert second.sources == []
    assert (await service.read_state(conversation_id, context))["messages"][-1].content == second.answer


async def test_format_repaired_answer_is_saved_as_final_history(setup, monkeypatch):
    service, context, _, model, _ = setup
    model.plain_final = True
    formatter = Mock()
    formatter.ainvoke = AsyncMock(return_value=ChatReplyResponse(
        intent="QUERY_ORDER", reply_type="answer", answer="修复后的最终回答",
        target={"order_no": "TEST-ORDER", "order_id": model.order_id},
        sources=[{"type": "order", "id": model.order_id}],
    ))
    monkeypatch.setattr(formatting, "build_chat_response_formatter", lambda: formatter)
    conversation_id = await service.create_conversation(context)
    reply = await service.send_message(conversation_id, "查 TEST-ORDER", context)
    assert reply.answer == "修复后的最终回答"
    state = await service.read_state(conversation_id, context)
    assert state["messages"][-1].content == reply.answer
    formatter.ainvoke.assert_awaited_once()


async def test_failed_explicit_switch_clears_previous_order_and_case(setup):
    service, context, router, model, _ = setup
    model.tool_name = "get_case"
    router.recognize.return_value = IntentResult(intent="EXPLAIN_CASE", order_no="TEST-ORDER")
    conversation_id = await service.create_conversation(context)
    await service.send_message(conversation_id, "解释 TEST-ORDER", context)
    assert (await service.read_state(conversation_id, context))["active_case_id"] == model.case_id
    router.recognize.return_value = IntentResult(intent="EXPLAIN_CASE", order_no="MISSING-ORDER")
    reply = await service.send_message(conversation_id, "解释 MISSING-ORDER", context)
    assert reply.reply_type == "error"
    state = await service.read_state(conversation_id, context)
    assert state["active_order_id"] is None
    assert state["active_order_no"] is None
    assert state["active_case_id"] is None
