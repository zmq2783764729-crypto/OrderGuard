import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain.tools import ToolRuntime

from app.conversation import tools
from app.conversation.context import ChatContext
from app.core.clock import FixedClock


NOW = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)


@pytest.fixture
def tool_dependencies(monkeypatch):
    session = object()
    manager = AsyncMock()
    manager.__aenter__.return_value = session
    factory = Mock(return_value=manager)
    context = ChatContext(
        tenant_id=uuid.uuid4(), actor_id="TEST:operator",
        session_factory=factory, clock=FixedClock(NOW),
    )
    runtime = ToolRuntime(
        state={}, context=context, config={}, stream_writer=lambda _: None,
        tool_call_id="test-call", store=None,
    )
    repository = Mock()
    repository.get_by_order_no = AsyncMock()
    constructor = Mock(return_value=repository)
    monkeypatch.setattr(tools, "OrderRepository", constructor)
    return runtime, repository, manager, constructor, session


async def test_order_tool_returns_only_serializable_authorized_fields(tool_dependencies):
    runtime, repository, manager, constructor, session = tool_dependencies
    order_id = uuid.uuid4()
    repository.get_by_order_no.return_value = SimpleNamespace(
        id=order_id, order_no="TEST-ORDER", status="SHIPPED",
        total_amount=Decimal("100.00"), paid_at=NOW, shipped_at=None,
        tenant_id=runtime.context.tenant_id, customer_note="PRIVATE NOTE",
    )
    result = await tools.get_order.coroutine(order_no="TEST-ORDER", runtime=runtime)
    constructor.assert_called_once_with(session)
    repository.get_by_order_no.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_no="TEST-ORDER",
    )
    assert result["found"] is True
    assert result["order_id"] == str(order_id)
    assert result["total_amount"] == "100.00"
    assert result["paid_at"] == NOW.isoformat()
    assert result["shipped_at"] is None
    assert result["queried_at"] == NOW.isoformat()
    assert result["sources"] == [{"type": "order", "id": str(order_id)}]
    assert "customer_note" not in result
    assert "tenant_id" not in result
    assert "PRIVATE NOTE" not in json.dumps(result)
    manager.__aexit__.assert_awaited_once()


async def test_absent_order_has_no_fabricated_fields_or_sources(tool_dependencies):
    runtime, repository, _, _, _ = tool_dependencies
    repository.get_by_order_no.return_value = None
    result = await tools.get_order.coroutine(order_no="NOT-FOUND", runtime=runtime)
    assert result == {"found": False, "message": "未找到该订单", "sources": []}


async def test_query_failure_is_not_disguised_as_absent_order(tool_dependencies):
    runtime, repository, manager, _, _ = tool_dependencies
    repository.get_by_order_no.side_effect = TimeoutError("database unavailable")
    with pytest.raises(TimeoutError):
        await tools.get_order.coroutine(order_no="TEST-ORDER", runtime=runtime)
    manager.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("tool", [tools.get_order, tools.get_logistics, tools.list_cases])
def test_model_visible_tool_schema_excludes_runtime_and_identity(tool):
    schema = tool.tool_call_schema.model_json_schema()
    assert set(schema["properties"]) == {"order_no"}
    assert schema["required"] == ["order_no"]


@pytest.fixture
def logistics_dependencies(tool_dependencies, monkeypatch):
    runtime, _, manager, _, session = tool_dependencies
    service = Mock()
    service.get_logistics_by_order_no = AsyncMock()
    constructor = Mock(return_value=service)
    monkeypatch.setattr(tools, "CaseQueryService", constructor)
    return runtime, service, manager, constructor, session


@pytest.mark.parametrize("has_event", [True, False])
async def test_logistics_tool_distinguishes_no_events_and_uses_server_clock(
    logistics_dependencies, has_event,
):
    runtime, service, manager, constructor, session = logistics_dependencies
    order_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4()) if has_event else None
    payload = {
        "order_id": order_id, "order_no": "TEST-ORDER", "event_id": event_id,
        "hours_since_last_event": 60.0 if has_event else None,
        "tracking_no_masked": "****1234" if has_event else None,
        "queried_at": NOW.isoformat(),
    }
    service.get_logistics_by_order_no.return_value = payload
    result = await tools.get_logistics.coroutine(order_no="TEST-ORDER", runtime=runtime)
    constructor.assert_called_once_with(session)
    service.get_logistics_by_order_no.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_no="TEST-ORDER", now=NOW,
    )
    assert result["found"] is True
    assert result["has_logistics"] is has_event
    assert result["hours_since_last_event"] == payload["hours_since_last_event"]
    expected_sources = [{"type": "order", "id": order_id}]
    if has_event:
        expected_sources.append({"type": "logistics", "id": event_id})
    assert result["sources"] == expected_sources
    assert "sources" not in payload
    manager.__aexit__.assert_awaited_once()


async def test_logistics_tool_returns_uniform_missing_order_result(logistics_dependencies):
    runtime, service, manager, _, _ = logistics_dependencies
    service.get_logistics_by_order_no.side_effect = tools.CaseQueryError("订单不存在")
    result = await tools.get_logistics.coroutine(order_no="NOT-FOUND", runtime=runtime)
    assert result == {"found": False, "message": "未找到该订单", "sources": []}
    manager.__aexit__.assert_awaited_once()


async def test_logistics_timeout_is_not_reported_as_missing_data(logistics_dependencies):
    runtime, service, manager, _, _ = logistics_dependencies
    service.get_logistics_by_order_no.side_effect = TimeoutError("database unavailable")
    with pytest.raises(TimeoutError):
        await tools.get_logistics.coroutine(order_no="TEST-ORDER", runtime=runtime)
    manager.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("case_count", [0, 1, 2, 21])
async def test_case_list_is_bounded_and_does_not_select_an_ambiguous_case(
    tool_dependencies, monkeypatch, case_count,
):
    from app.domain.enums import AnomalyType, CaseStatus

    runtime, order_repository, manager, _, _ = tool_dependencies
    order = SimpleNamespace(id=uuid.uuid4(), order_no="TEST-ORDER")
    order_repository.get_by_order_no.return_value = order
    cases = [SimpleNamespace(
        id=uuid.uuid4(), anomaly_type=AnomalyType.LOGISTICS_STALLED,
        status=CaseStatus.DETECTED, detected_at=NOW,
        detection_evidence=[{"private": "PRIVATE EVIDENCE"}],
    ) for _ in range(case_count)]
    case_repository = Mock()
    case_repository.list_cases = AsyncMock(return_value=cases)
    monkeypatch.setattr(tools, "CaseRepository", Mock(return_value=case_repository))
    result = await tools.list_cases.coroutine(order_no="TEST-ORDER", runtime=runtime)
    order_repository.get_by_order_no.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_no="TEST-ORDER",
    )
    case_repository.list_cases.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_id=order.id, limit=21,
    )
    assert result["found"] is True
    assert result["has_cases"] is (case_count > 0)
    assert result["requires_case_selection"] is (case_count > 1)
    assert result["has_more"] is (case_count > 20)
    assert len(result["cases"]) == min(case_count, 20)
    assert len(result["sources"]) == min(case_count, 20) + 1
    assert result["queried_at"] == NOW.isoformat()
    assert "selected_case_id" not in result
    assert "PRIVATE EVIDENCE" not in json.dumps(result)
    assert {row["id"] for row in result["sources"] if row["type"] == "case"} == {
        str(case.id) for case in cases[:20]
    }
    manager.__aexit__.assert_awaited_once()


async def test_case_list_stops_when_order_is_absent(tool_dependencies, monkeypatch):
    runtime, order_repository, _, _, _ = tool_dependencies
    order_repository.get_by_order_no.return_value = None
    case_constructor = Mock()
    monkeypatch.setattr(tools, "CaseRepository", case_constructor)
    result = await tools.list_cases.coroutine(order_no="NOT-FOUND", runtime=runtime)
    assert result == {"found": False, "message": "未找到该订单", "sources": []}
    case_constructor.assert_not_called()


async def test_case_list_failure_is_not_reported_as_no_cases(tool_dependencies, monkeypatch):
    runtime, order_repository, manager, _, _ = tool_dependencies
    order_repository.get_by_order_no.return_value = SimpleNamespace(id=uuid.uuid4())
    case_repository = Mock()
    case_repository.list_cases = AsyncMock(side_effect=TimeoutError("database unavailable"))
    monkeypatch.setattr(tools, "CaseRepository", Mock(return_value=case_repository))
    with pytest.raises(TimeoutError):
        await tools.list_cases.coroutine(order_no="TEST-ORDER", runtime=runtime)
    manager.__aexit__.assert_awaited_once()


@pytest.fixture
def case_dependencies(tool_dependencies, monkeypatch):
    from app.domain.enums import AnomalyType, CaseStatus

    runtime, order_repository, manager, _, _ = tool_dependencies
    order = SimpleNamespace(id=uuid.uuid4(), order_no="TEST-ORDER")
    case = SimpleNamespace(
        id=uuid.uuid4(), order_id=order.id,
        anomaly_type=AnomalyType.LOGISTICS_STALLED, status=CaseStatus.DETECTED,
        rule_version="historical-v1", detected_at=NOW,
        detection_evidence=[],
    )
    order_repository.get_by_order_no.return_value = order
    case_repository = Mock()
    case_repository.get_by_id = AsyncMock(return_value=case)
    monkeypatch.setattr(tools, "CaseRepository", Mock(return_value=case_repository))
    return runtime, order_repository, case_repository, manager, order, case


async def test_case_tool_returns_bounded_historical_evidence(case_dependencies):
    runtime, order_repository, repository, manager, order, case = case_dependencies
    case.detection_evidence = [{
        "field_name": "f" * 200, "observed_value": "o" * 600,
        "expected_condition": "e" * 600, "customer_note": "PRIVATE CUSTOMER",
    } for _ in range(25)]
    case.version = 1
    case.monitor_count = 0
    result = await tools.get_case.coroutine(
        order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
    )
    order_repository.get_by_order_no.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_no="TEST-ORDER",
    )
    repository.get_by_id.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, case_id=case.id,
    )
    assert result["found"] is True
    assert result["rule_version"] == "historical-v1"
    assert result["detected_at"] == NOW.isoformat()
    assert result["queried_at"] == NOW.isoformat()
    assert result["case_id"] == str(case.id)
    assert len(result["detection_evidence"]) == 20
    assert result["detection_evidence"][0] == {
        "field_name": "f" * 100, "observed_value": "o" * 500,
        "expected_condition": "e" * 500,
    }
    assert len(case.detection_evidence) == 25
    assert result["sources"] == [
        {"type": "order", "id": str(order.id)}, {"type": "case", "id": str(case.id)},
    ]
    assert "PRIVATE CUSTOMER" not in json.dumps(result)
    manager.__aexit__.assert_awaited_once()


async def test_case_tool_returns_historical_duration_not_current_clock_age(case_dependencies):
    runtime, _, _, _, _, case = case_dependencies
    case.detected_at = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    case.version = 1
    case.monitor_count = 0
    case.detection_evidence = [{
        "field_name": "last_logistics_event_at",
        "observed_value": "2026-11-28T20:00:00Z",
        "expected_condition": "物流轨迹应在48小时内更新",
    }]
    result = await tools.get_case.coroutine(order_no="TEST-ORDER", case_id=case.id, runtime=runtime)
    assert runtime.context.clock.now() == NOW
    assert result["hours_without_update_at_detection"] == 60.0
    assert result["queried_at"] == NOW.isoformat()


@pytest.mark.parametrize("reason", ["no_order", "no_case", "wrong_order"])
async def test_case_tool_does_not_reveal_mismatched_case(case_dependencies, reason):
    runtime, order_repository, repository, _, _, case = case_dependencies
    if reason == "no_order":
        order_repository.get_by_order_no.return_value = None
    elif reason == "no_case":
        repository.get_by_id.return_value = None
    else:
        case.order_id = uuid.uuid4()
    result = await tools.get_case.coroutine(
        order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
    )
    assert result == {
        "found": False, "message": "未找到匹配的订单和 Case", "sources": [],
    }
    if reason == "no_order":
        repository.get_by_id.assert_not_awaited()


async def test_case_detail_timeout_does_not_become_missing_case(case_dependencies):
    runtime, _, repository, manager, _, case = case_dependencies
    repository.get_by_id.side_effect = TimeoutError("database unavailable")
    with pytest.raises(TimeoutError):
        await tools.get_case.coroutine(order_no="TEST-ORDER", case_id=case.id, runtime=runtime)
    manager.__aexit__.assert_awaited_once()


def test_case_detail_schema_only_exposes_order_number_and_case_id():
    schema = tools.get_case.tool_call_schema.model_json_schema()
    assert set(schema["properties"]) == {"order_no", "case_id"}
    assert schema["properties"]["case_id"]["format"] == "uuid"


async def test_policy_is_selected_from_verified_case(case_dependencies):
    runtime, order_repository, repository, manager, order, case = case_dependencies
    result = await tools.get_operation_policy.coroutine(
        order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
    )
    order_repository.get_by_order_no.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, order_no="TEST-ORDER",
    )
    repository.get_by_id.assert_awaited_once_with(
        tenant_id=runtime.context.tenant_id, case_id=case.id,
    )
    assert result["found"] is True
    assert result["has_policy"] is True
    assert result["policy"]["policy_id"] == "LOGISTICS-STALLED-001"
    assert result["policy"]["version"] == "2026-11-v1"
    assert result["sources"] == [
        {"type": "order", "id": str(order.id)},
        {"type": "case", "id": str(case.id)},
        {"type": "policy", "id": "LOGISTICS-STALLED-001"},
    ]
    assert result["queried_at"] == NOW.isoformat()
    manager.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("anomaly_type", ["SHIPMENT_TIMEOUT", "OUT_OF_STOCK"])
async def test_absent_policy_is_not_fabricated(case_dependencies, anomaly_type):
    from app.domain.enums import AnomalyType

    runtime, _, _, _, order, case = case_dependencies
    case.anomaly_type = AnomalyType(anomaly_type)
    result = await tools.get_operation_policy.coroutine(
        order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
    )
    assert result["found"] is True
    assert result["has_policy"] is False
    assert result["policy"] is None
    assert result["sources"] == [
        {"type": "order", "id": str(order.id)}, {"type": "case", "id": str(case.id)},
    ]


@pytest.mark.parametrize("reason", ["no_order", "no_case", "wrong_order"])
async def test_policy_cannot_be_read_for_mismatched_case(case_dependencies, reason):
    runtime, order_repository, repository, _, _, case = case_dependencies
    if reason == "no_order":
        order_repository.get_by_order_no.return_value = None
    elif reason == "no_case":
        repository.get_by_id.return_value = None
    else:
        case.order_id = uuid.uuid4()
    result = await tools.get_operation_policy.coroutine(
        order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
    )
    assert result == {
        "found": False, "message": "未找到匹配的订单和 Case", "sources": [],
    }
    if reason == "no_order":
        repository.get_by_id.assert_not_awaited()


async def test_policy_query_timeout_is_not_reported_as_absent_policy(case_dependencies):
    runtime, _, repository, manager, _, case = case_dependencies
    repository.get_by_id.side_effect = TimeoutError("database unavailable")
    with pytest.raises(TimeoutError):
        await tools.get_operation_policy.coroutine(
            order_no="TEST-ORDER", case_id=case.id, runtime=runtime,
        )
    manager.__aexit__.assert_awaited_once()


def test_policy_schema_excludes_model_selected_policy_and_authority():
    schema = tools.get_operation_policy.tool_call_schema.model_json_schema()
    assert set(schema["properties"]) == {"order_no", "case_id"}
    assert schema["properties"]["case_id"]["format"] == "uuid"
