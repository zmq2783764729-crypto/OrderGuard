import asyncio
import io
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agent import factory
from app.conversation import assistant, tools, tracing
from app.conversation.context import ChatContext
from app.conversation.schemas import IntentResult
from app.core.clock import FixedClock
from app.db.seed import DEMO_NOW


ORDER_ID = "00000000-0000-0000-0000-000000000101"
EVENT_ID = "00000000-0000-0000-0000-000000000201"


def records(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.fixture
def trace():
    stream = io.StringIO()
    return tracing.ToolTraceHandler(stream=stream), stream


async def start(handler, run_id, **kwargs):
    await handler.on_tool_start(
        {"name": "get_order"}, "{}", run_id=run_id, **kwargs,
    )


async def test_success_has_timing_correlation_and_evidence_only(trace, monkeypatch):
    handler, stream = trace
    clock = iter([10.0, 10.025])
    monkeypatch.setattr(tracing, "perf_counter", lambda: next(clock))
    run_id, parent_id = uuid.uuid4(), uuid.uuid4()
    await start(handler, run_id, parent_run_id=parent_id, inputs={
        "order_no": "DEMO-NORMAL-001", "tenant_id": "PRIVATE TENANT",
        "api_key": "PRIVATE KEY", "runtime": object(),
    })
    await handler.on_tool_end(ToolMessage(
        content=json.dumps({
            "found": True, "sources": [{"type": "order", "id": ORDER_ID}],
            "customer_note": "PRIVATE CUSTOMER", "total_amount": "199.00",
        }), tool_call_id="call-1", name="get_order",
    ), run_id=run_id)
    first, last = records(stream)
    assert first["arguments"] == {"order_no": "DEMO-NORMAL-001"}
    assert first["parent_run_id"] == str(parent_id)
    assert first["run_id"] == last["run_id"] == str(run_id)
    assert last["elapsed_ms"] == 25.0
    assert last["status"] == "success"
    assert last["sources"] == [{"type": "order", "id": ORDER_ID}]
    assert "PRIVATE" not in stream.getvalue()
    assert "199.00" not in stream.getvalue()
    assert not handler._started


@pytest.mark.parametrize("order_no,expected", [
    ("MERCHANT-PRIVATE-1234", "****1234"),
    ("short", "****hort"),
    ("secret\nforged log", "[redacted]"),
    ("x" * 1000, "[redacted]"),
])
async def test_non_demo_identifiers_are_masked(trace, order_no, expected):
    handler, stream = trace
    run_id = uuid.uuid4()
    await handler.on_tool_start(
        {"name": "get_order"}, json.dumps({"order_no": order_no}), run_id=run_id,
    )
    await handler.on_tool_end({"found": False}, run_id=run_id)
    assert records(stream)[0]["arguments"] == {"order_no": expected}
    assert records(stream)[1]["status"] == "not_found"


@pytest.mark.parametrize("output,status", [
    ({"found": False}, "not_found"),
    ({"error": "PRIVATE ERROR"}, "error"),
    ({"isError": True}, "error"),
    ("not json: PRIVATE ERROR", "unknown"),
    ("x" * 65537, "unknown"),
    (ToolMessage(content="PRIVATE ERROR", tool_call_id="bad", status="error"), "error"),
    (ToolMessage(content=[{"type": "text", "text": '{"found": true}'}],
                 tool_call_id="ok"), "success"),
])
async def test_error_and_absence_are_distinguished(trace, output, status):
    handler, stream = trace
    run_id = uuid.uuid4()
    await start(handler, run_id)
    await handler.on_tool_end(output, run_id=run_id)
    assert records(stream)[-1]["status"] == status
    assert "PRIVATE ERROR" not in stream.getvalue()


async def test_exception_records_only_type_and_cleans_up(trace):
    handler, stream = trace
    run_id = uuid.uuid4()
    await start(handler, run_id)
    await handler.on_tool_error(TimeoutError("secret connection string"), run_id=run_id)
    assert records(stream)[-1]["error_type"] == "TimeoutError"
    assert "secret" not in stream.getvalue()
    assert not handler._started
    await handler.on_tool_end({}, run_id=run_id)
    assert len(records(stream)) == 2


async def test_structured_output_and_unknown_callbacks_are_ignored(trace):
    handler, stream = trace
    run_id = uuid.uuid4()
    await handler.on_tool_start(
        {"name": "ChatReplyResponse"}, "PRIVATE ANSWER", run_id=run_id,
    )
    await handler.on_tool_end("PRIVATE ANSWER", run_id=run_id)
    await handler.on_tool_error(RuntimeError("PRIVATE ERROR"), run_id=uuid.uuid4())
    assert stream.getvalue() == ""


async def test_malformed_evidence_is_not_logged(trace):
    handler, stream = trace
    run_id = uuid.uuid4()
    await start(handler, run_id)
    await handler.on_tool_end({"found": True, "sources": [
        {"type": "order", "id": ORDER_ID},
        {"type": "order", "id": "PRIVATE CUSTOMER"},
        {"type": ["order"], "id": ORDER_ID},
        "PRIVATE TEXT",
    ]}, run_id=run_id)
    assert records(stream)[-1]["sources"] == [{"type": "order", "id": ORDER_ID}]
    assert "PRIVATE" not in stream.getvalue()


async def test_parallel_tools_keep_independent_run_ids(trace):
    handler, stream = trace
    first, second = uuid.uuid4(), uuid.uuid4()
    await asyncio.gather(start(handler, first), start(handler, second))
    await asyncio.gather(
        handler.on_tool_end({"found": False}, run_id=second),
        handler.on_tool_end({"found": True}, run_id=first),
    )
    endings = {row["run_id"]: row["status"] for row in records(stream)
               if row["event"] == "tool_end"}
    assert endings == {str(first): "success", str(second): "not_found"}
    assert not handler._started


class ScriptedModel(BaseChatModel):
    """Runs the real LangChain loop with predetermined messages, offline."""

    selected_tool: str = "get_order"

    @property
    def _llm_type(self):
        return "offline-tool-trace-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if any(isinstance(message, ToolMessage) and message.name == self.selected_tool
               for message in messages):
            call = {
                "name": "ChatReplyResponse", "id": "reply-call",
                "args": {
                    "intent": "QUERY_ORDER", "reply_type": "answer", "answer": "订单已发货。",
                    "target": {"order_no": "DEMO-NORMAL-001", "order_id": ORDER_ID},
                    "sources": [{"type": "order", "id": ORDER_ID}],
                },
            }
        else:
            call = {"name": self.selected_tool, "id": "order-call",
                    "args": {"order_no": "DEMO-NORMAL-001"}}
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))])


@pytest.mark.parametrize("failure", [False, True])
async def test_real_agent_loop_triggers_callbacks_without_live_model(trace, monkeypatch, failure):
    handler, stream = trace
    monkeypatch.setattr(factory, "build_model", lambda: ScriptedModel())
    router = Mock()
    router.recognize = AsyncMock(return_value=IntentResult(
        intent="QUERY_ORDER", order_no="DEMO-NORMAL-001",
    ))
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    repository = Mock()
    repository.get_by_order_no = AsyncMock(return_value=SimpleNamespace(
        id=uuid.UUID(ORDER_ID), order_no="DEMO-NORMAL-001", status="SHIPPED",
        total_amount="199.00", paid_at=None, shipped_at=None,
    ))
    if failure:
        repository.get_by_order_no.side_effect = TimeoutError("PRIVATE DATABASE URL")
    monkeypatch.setattr(tools, "OrderRepository", Mock(return_value=repository))
    manager = AsyncMock()
    manager.__aenter__.return_value = object()
    context = ChatContext(
        tenant_id=uuid.uuid4(), actor_id="TEST:operator",
        session_factory=Mock(return_value=manager), clock=FixedClock(DEMO_NOW),
    )
    service = assistant.ConversationAssistant(callbacks=[handler])
    if failure:
        with pytest.raises(TimeoutError):
            await service.reply("查 DEMO-NORMAL-001 的状态", context)
        first, last = records(stream)
        assert first["event"] == "tool_start"
        assert last["event"] == "tool_error"
        assert last["error_type"] == "TimeoutError"
        assert "PRIVATE DATABASE URL" not in stream.getvalue()
        assert not handler._started
        return
    reply = await service.reply("查 DEMO-NORMAL-001 的状态", context)
    assert reply.target.order_id == uuid.UUID(ORDER_ID)
    repository.get_by_order_no.assert_awaited_once_with(
        tenant_id=context.tenant_id, order_no="DEMO-NORMAL-001",
    )
    first, last = records(stream)
    assert first["event"] == "tool_start"
    assert last["event"] == "tool_end"
    assert last["status"] == "success"
    assert last["sources"] == [{"type": "order", "id": ORDER_ID}]


async def test_native_logistics_tool_call_has_logistics_evidence_in_trace(monkeypatch):
    stream = io.StringIO()
    handler = tracing.ToolTraceHandler(stream=stream, tool_names={"get_order", "get_logistics"})
    monkeypatch.setattr(factory, "build_model", lambda: ScriptedModel(selected_tool="get_logistics"))
    router = Mock()
    router.recognize = AsyncMock(return_value=IntentResult(
        intent="QUERY_LOGISTICS", order_no="DEMO-NORMAL-001",
    ))
    monkeypatch.setattr(assistant, "IntentRouter", lambda: router)
    service = Mock()
    service.get_logistics_by_order_no = AsyncMock(return_value={
        "order_id": ORDER_ID, "order_no": "DEMO-NORMAL-001", "event_id": EVENT_ID,
        "hours_since_last_event": 60.0, "queried_at": DEMO_NOW.isoformat(),
    })
    monkeypatch.setattr(tools, "CaseQueryService", Mock(return_value=service))
    manager = AsyncMock()
    manager.__aenter__.return_value = object()
    context = ChatContext(
        tenant_id=uuid.uuid4(), actor_id="TEST:operator",
        session_factory=Mock(return_value=manager), clock=FixedClock(DEMO_NOW),
    )
    reply = await assistant.ConversationAssistant(callbacks=[handler]).reply(
        "DEMO-NORMAL-001 的物流呢", context,
    )
    assert reply.intent.value == "QUERY_LOGISTICS"
    service.get_logistics_by_order_no.assert_awaited_once_with(
        tenant_id=context.tenant_id, order_no="DEMO-NORMAL-001", now=DEMO_NOW,
    )
    first, last = records(stream)
    assert first["tool"] == last["tool"] == "get_logistics"
    assert last["status"] == "success"
    assert last["sources"] == [
        {"type": "order", "id": ORDER_ID}, {"type": "logistics", "id": EVENT_ID},
    ]
