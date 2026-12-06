import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.conversation import demo
from app.conversation.schemas import ChatReplyResponse


@pytest.fixture
def dependencies(monkeypatch):
    monkeypatch.setattr(demo, "get_settings", lambda: SimpleNamespace(app_env="test"))
    engine = SimpleNamespace(dispose=AsyncMock())
    monkeypatch.setattr(demo, "engine", engine)
    service = SimpleNamespace(reply=AsyncMock(return_value=ChatReplyResponse(
        intent="QUERY_ORDER", reply_type="answer", answer="订单已发货。",
    )))
    constructor = Mock(return_value=service)
    monkeypatch.setattr(demo, "ConversationAssistant", constructor)
    return engine, service, constructor


@pytest.mark.parametrize("enabled", [True, False])
async def test_demo_keeps_trace_on_stderr_and_reply_on_stdout(
    dependencies, capsys, enabled,
):
    engine, service, constructor = dependencies

    async def respond(**kwargs):
        callbacks = constructor.call_args.kwargs["callbacks"]
        if callbacks:
            handler = callbacks[0]
            run_id = uuid.uuid4()
            await handler.on_tool_start(
                {"name": "get_order"}, '{"order_no":"DEMO-NORMAL-001"}', run_id=run_id,
            )
            await handler.on_tool_end({"found": True}, run_id=run_id)
        return ChatReplyResponse(intent="QUERY_ORDER", reply_type="answer", answer="订单已发货。")

    service.reply.side_effect = respond
    await demo.main("查 DEMO-NORMAL-001", trace=enabled)
    output = capsys.readouterr()
    assert json.loads(output.out)["answer"] == "订单已发货。"
    if enabled:
        assert [json.loads(line)["event"] for line in output.err.splitlines()] == [
            "tool_start", "tool_end",
        ]
    else:
        assert output.err == ""
        constructor.assert_called_once_with(callbacks=None)
    context = service.reply.call_args.kwargs["context"]
    assert context.tenant_id == demo.DEMO_TENANT_ID
    assert context.clock.now() == demo.DEMO_NOW
    engine.dispose.assert_awaited_once()


async def test_demo_disposes_connections_after_run_failure(dependencies):
    engine, service, _ = dependencies
    service.reply.side_effect = TimeoutError("provider unavailable")
    with pytest.raises(TimeoutError):
        await demo.main("查 DEMO-NORMAL-001")
    engine.dispose.assert_awaited_once()


async def test_demo_rejects_production_environment(dependencies, monkeypatch):
    engine, _, constructor = dependencies
    monkeypatch.setattr(demo, "get_settings", lambda: SimpleNamespace(app_env="production"))
    with pytest.raises(RuntimeError, match="演示身份"):
        await demo.main("查 DEMO-NORMAL-001")
    constructor.assert_not_called()
    engine.dispose.assert_awaited_once()
