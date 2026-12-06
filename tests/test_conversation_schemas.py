import uuid

import pytest
from pydantic import ValidationError

from app.conversation.schemas import (
    ChatMessageRequest,
    ChatReplyResponse,
    IntentResult,
    IntentType,
)


def test_related_queries_preserve_both_tasks():
    result = IntentResult.model_validate({
        "intent": "QUERY_LOGISTICS",
        "related_intents": ["EXPLAIN_CASE"],
        "order_no": "DEMO-STALLED-001",
    })
    assert result.intent == IntentType.QUERY_LOGISTICS
    assert result.related_intents == ["EXPLAIN_CASE"]
    assert result.order_no == "DEMO-STALLED-001"


@pytest.mark.parametrize("field,value", [
    ("tenant_id", str(uuid.uuid4())),
    ("actor_role", "SUPERVISOR"),
    ("sql", "SELECT * FROM orders"),
    ("tool_name", "approve_case"),
    ("mode", "INVESTIGATION"),
])
def test_intent_rejects_model_supplied_authority_fields(field, value):
    with pytest.raises(ValidationError):
        IntentResult.model_validate({"intent": "QUERY_ORDER", field: value})


@pytest.mark.parametrize("intent", ["INVESTIGATE_CASE", "SET_PREFERENCE", "APPROVE"])
def test_related_queries_cannot_include_write_tasks(intent):
    with pytest.raises(ValidationError):
        IntentResult(intent="QUERY_ORDER", related_intents=[intent])


@pytest.mark.parametrize("style", ["concise", "detailed"])
def test_explicit_response_styles_are_supported(style):
    result = IntentResult(intent="SET_PREFERENCE", requested_response_style=style)
    assert result.requested_response_style == style


@pytest.mark.parametrize("style", ["免审批", {"allow_refund": True}])
def test_preferences_cannot_encode_permissions(style):
    with pytest.raises(ValidationError):
        IntentResult(intent="SET_PREFERENCE", requested_response_style=style)


def test_missing_target_can_be_represented_as_clarification():
    intent = IntentResult(
        intent="CLARIFY", needs_clarification=True,
        clarification_question="请提供订单号。",
    )
    reply = ChatReplyResponse(
        intent=intent.intent, reply_type="clarification",
        answer=intent.clarification_question,
    )
    assert reply.target is None
    assert reply.requires_confirmation is False
    assert reply.sources == []


@pytest.mark.parametrize("message", ["", "   ", "查" * 2001])
def test_empty_or_oversized_message_is_rejected(message):
    with pytest.raises(ValidationError):
        ChatMessageRequest(message=message)


def test_message_cannot_supply_tenant_identity():
    with pytest.raises(ValidationError):
        ChatMessageRequest(message="查订单", tenant_id=str(uuid.uuid4()))


def test_reply_serializes_target_and_evidence_references():
    order_id = uuid.uuid4()
    reply = ChatReplyResponse(
        intent="QUERY_ORDER", reply_type="answer", answer="订单已发货。",
        target={"order_no": "DEMO-NORMAL-001", "order_id": order_id},
        sources=[{"type": "order", "id": str(order_id)}],
    )
    payload = reply.model_dump(mode="json")
    assert payload["target"]["order_id"] == str(order_id)
    assert payload["sources"] == [{"type": "order", "id": str(order_id)}]
    assert payload["conversation_id"] is None
