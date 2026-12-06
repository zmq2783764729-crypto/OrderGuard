import json
import uuid

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.conversation.targets import current_target_update


ORDER_ID = str(uuid.UUID(int=1))
CASE_ID = str(uuid.UUID(int=2))


def tool_result(name="get_order", **changes):
    payload = {
        "found": True, "order_no": "ORDER-A", "order_id": ORDER_ID,
        "sources": [{"type": "order", "id": ORDER_ID}],
    }
    if name == "get_case":
        payload.update(case_id=CASE_ID)
        payload["sources"].append({"type": "case", "id": CASE_ID})
    payload.update(changes)
    return ToolMessage(name=name, tool_call_id="read-1", content=json.dumps(payload))


@pytest.mark.parametrize("name", ["get_order", "get_logistics", "get_case"])
def test_successful_read_establishes_verified_target(name):
    update = current_target_update({"messages": [tool_result(name)]}, "ORDER-A")
    assert update == {
        "active_order_id": ORDER_ID, "active_order_no": "ORDER-A",
        "active_case_id": CASE_ID if name == "get_case" else None,
    }


@pytest.mark.parametrize("changes", [
    {"found": False}, {"order_no": "ORDER-B"}, {"order_id": "invented"},
    {"sources": []}, {"sources": None},
])
def test_unverified_read_cannot_establish_target(changes):
    assert current_target_update({"messages": [tool_result(**changes)]}, "ORDER-A") == {}


@pytest.mark.parametrize("name", ["list_cases", "get_operation_policy", "unknown"])
def test_discovery_and_other_tools_cannot_select_case(name):
    message = tool_result(name, case_id=CASE_ID)
    assert current_target_update({"messages": [message]}, "ORDER-A") == {}


def test_model_target_alone_is_not_evidence():
    result = {"messages": [AIMessage(content="已查到 ORDER-A")],
              "structured_response": {"target": {"order_id": ORDER_ID}}}
    assert current_target_update(result, "ORDER-A") == {}


def test_same_order_preserves_case_but_new_order_clears_it():
    result = {"messages": [tool_result()], "active_order_id": ORDER_ID,
              "active_order_no": "ORDER-A", "active_case_id": CASE_ID}
    assert current_target_update(result, "ORDER-A")["active_case_id"] == CASE_ID
    result["active_order_no"] = "ORDER-B"
    assert current_target_update(result, "ORDER-A")["active_case_id"] is None


def test_conflicting_order_ids_clear_target():
    other_id = str(uuid.UUID(int=3))
    result = {"messages": [tool_result(), tool_result(
        order_id=other_id, sources=[{"type": "order", "id": other_id}],
    )]}
    assert current_target_update(result, "ORDER-A") == {
        "active_order_id": None, "active_order_no": None, "active_case_id": None,
    }


@pytest.mark.parametrize("content", ["not-json", "[]", "null"])
def test_malformed_payload_does_not_update_target(content):
    message = ToolMessage(name="get_order", tool_call_id="read-1", content=content)
    assert current_target_update({"messages": [message]}, "ORDER-A") == {}


def test_tool_error_does_not_update_target():
    message = tool_result().model_copy(update={"status": "error"})
    assert current_target_update({"messages": [message]}, "ORDER-A") == {}
