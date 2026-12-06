from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from app.conversation import intents
from app.conversation.prompts import INTENT_SYSTEM_PROMPT
from app.conversation.schemas import IntentResult, IntentType


@pytest.fixture
def router(monkeypatch):
    recognizer = Mock()
    recognizer.ainvoke = AsyncMock()
    model = Mock()
    model.with_structured_output.return_value = recognizer
    monkeypatch.setattr(intents, "build_model", Mock(return_value=model))
    instance = intents.IntentRouter()
    model.with_structured_output.assert_called_once_with(
        IntentResult, method="function_calling",
    )
    return instance, recognizer


async def test_input_is_sent_as_user_message_with_separate_system_rules(router):
    instance, recognizer = router
    expected = IntentResult(
        intent="QUERY_LOGISTICS", related_intents=["EXPLAIN_CASE"],
        order_no="DEMO-STALLED-001",
    )
    recognizer.ainvoke.return_value = expected
    result = await instance.recognize("  查看 DEMO-STALLED-001 物流并解释异常  ")
    assert result == expected
    recognizer.ainvoke.assert_awaited_once_with([
        {"role": "system", "content": INTENT_SYSTEM_PROMPT},
        {"role": "user", "content": "查看 DEMO-STALLED-001 物流并解释异常"},
    ])


async def test_target_reference_is_preserved_without_inventing_order(router):
    instance, recognizer = router
    recognizer.ainvoke.return_value = {
        "intent": "QUERY_LOGISTICS", "use_current_target": True,
    }
    result = await instance.recognize("它到哪了")
    assert result.use_current_target is True
    assert result.order_no is None
    assert result.case_id is None


@pytest.mark.parametrize("payload", [
    {"intent": "UNKNOWN"},
    {"intent": "QUERY_ORDER", "tenant_id": "forged"},
    {"intent": "QUERY_ORDER", "related_intents": ["INVESTIGATE_CASE"]},
    None,
])
async def test_invalid_model_output_falls_back_to_clarification(router, payload):
    instance, recognizer = router
    recognizer.ainvoke.return_value = payload
    result = await instance.recognize("查订单")
    assert result.intent == IntentType.CLARIFY
    assert result.needs_clarification is True
    assert result.clarification_question
    assert result.order_no is None


async def test_parser_error_falls_back_to_clarification(router):
    instance, recognizer = router
    recognizer.ainvoke.side_effect = OutputParserException("invalid output")
    result = await instance.recognize("查订单")
    assert result.intent == IntentType.CLARIFY
    assert result.needs_clarification is True


@pytest.mark.parametrize("message", ["", "   ", "查" * 2001])
async def test_invalid_input_is_rejected_before_model_call(router, message):
    instance, recognizer = router
    with pytest.raises(ValidationError):
        await instance.recognize(message)
    recognizer.ainvoke.assert_not_awaited()


async def test_provider_timeout_is_not_disguised_as_user_ambiguity(router):
    instance, recognizer = router
    recognizer.ainvoke.side_effect = TimeoutError("provider unavailable")
    with pytest.raises(TimeoutError):
        await instance.recognize("查 DEMO-STALLED-001")
