"""Offline reproducer for the observed missing-structured-response traceback."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent import factory
from app.conversation import assistant, formatting, tools
from app.conversation.context import ChatContext
from app.conversation.schemas import ChatReplyResponse, IntentResult
from app.core.clock import FixedClock
from app.db.seed import DEMO_NOW


class PlainTextModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "offline-plain-text-reproducer"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content="普通文本回答，没有调用结构化输出工具。",
        ))])


async def test_native_agent_exits_without_structured_response_on_plain_text(monkeypatch):
    monkeypatch.setattr(factory, "build_model", lambda: PlainTextModel())
    result = await factory.build_conversation_agent().ainvoke(
        {"messages": [{"role": "user", "content": "查 TEST-ORDER"}]}, context=object(),
    )
    assert result.get("structured_response") is None
    assert isinstance(result["messages"][-1], AIMessage)
    assert result["messages"][-1].tool_calls == []


async def test_plain_text_without_tool_facts_returns_controlled_error(monkeypatch):
    monkeypatch.setattr(factory, "build_model", lambda: PlainTextModel())
    router = Mock()
    router.recognize = AsyncMock(return_value=IntentResult(
        intent="QUERY_ORDER", order_no="TEST-ORDER",
    ))
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    reply = await assistant.ConversationAssistant().reply("查 TEST-ORDER", object())
    assert reply.reply_type == "error"
    assert reply.sources == []


class ToolThenTextModel(PlainTextModel):
    calls: int = 0

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        if any(isinstance(message, ToolMessage) for message in messages):
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[{
            "name": "get_order", "id": "order-call", "args": {"order_no": "TEST-ORDER"},
        }]))])


async def test_native_tool_then_plain_text_is_repaired_without_query_replay(monkeypatch):
    model = ToolThenTextModel()
    monkeypatch.setattr(factory, "build_model", lambda: model)
    router = Mock()
    router.recognize = AsyncMock(return_value=IntentResult(intent="QUERY_ORDER", order_no="TEST-ORDER"))
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    order_id = uuid.uuid4()
    repository = Mock()
    repository.get_by_order_no = AsyncMock(return_value=SimpleNamespace(
        id=order_id, order_no="TEST-ORDER", status="SHIPPED", total_amount="199.00",
        paid_at=None, shipped_at=None,
    ))
    monkeypatch.setattr(tools, "OrderRepository", Mock(return_value=repository))
    manager = AsyncMock()
    manager.__aenter__.return_value = object()
    context = ChatContext(
        tenant_id=uuid.uuid4(), actor_id="TEST:operator",
        session_factory=Mock(return_value=manager), clock=FixedClock(DEMO_NOW),
    )
    formatter = Mock()
    formatter.ainvoke = AsyncMock(return_value=ChatReplyResponse(
        intent="QUERY_ORDER", reply_type="answer", answer="订单已发货。",
        target={"order_no": "TEST-ORDER", "order_id": order_id},
        sources=[{"type": "order", "id": str(order_id)}],
    ))
    monkeypatch.setattr(formatting, "build_chat_response_formatter", lambda: formatter)
    reply = await assistant.ConversationAssistant().reply("查 TEST-ORDER", context)
    assert reply.reply_type == "answer"
    assert reply.target.order_id == order_id
    assert model.calls == 2
    repository.get_by_order_no.assert_awaited_once()
    formatter.ainvoke.assert_awaited_once()
