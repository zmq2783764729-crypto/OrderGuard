import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.conversation import resolver
from app.conversation.schemas import IntentResult


@pytest.fixture
def dependencies(monkeypatch):
    tenant_id, order_id, case_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    order = SimpleNamespace(id=order_id, order_no="TEST-ORDER")
    case = SimpleNamespace(id=case_id, order_id=order_id)
    orders = Mock()
    orders.get_by_order_no = AsyncMock(return_value=order)
    cases = Mock()
    cases.list_cases = AsyncMock(return_value=[case])
    cases.get_by_id = AsyncMock(return_value=case)
    monkeypatch.setattr(resolver, "OrderRepository", Mock(return_value=orders))
    monkeypatch.setattr(resolver, "CaseRepository", Mock(return_value=cases))
    manager = AsyncMock()
    manager.__aenter__.return_value = object()
    context = SimpleNamespace(tenant_id=tenant_id, session_factory=Mock(return_value=manager))
    intent = IntentResult(intent="EXPLAIN_CASE", order_no=order.order_no)
    return context, intent, orders, cases, order, case, manager


async def test_unique_case_produces_verified_serializable_target(dependencies):
    context, intent, orders, cases, order, case, manager = dependencies
    target = await resolver.resolve_case_target(context, intent, "为什么 TEST-ORDER 异常")
    assert target.order_id == order.id
    assert target.case_id == case.id
    orders.get_by_order_no.assert_awaited_once_with(
        tenant_id=context.tenant_id, order_no="TEST-ORDER",
    )
    cases.list_cases.assert_awaited_once_with(
        tenant_id=context.tenant_id, order_id=order.id, limit=2,
    )
    cases.get_by_id.assert_not_awaited()
    assert target.model_dump(mode="json")["case_id"] == str(case.id)
    manager.__aexit__.assert_awaited_once()


async def test_explicit_case_is_validated_without_default_selection(dependencies):
    context, intent, _, cases, _, case, _ = dependencies
    intent.case_id = case.id
    target = await resolver.resolve_case_target(
        context, intent, f"解释 TEST-ORDER 的 Case {str(case.id).upper()}",
    )
    assert target.case_id == case.id
    cases.get_by_id.assert_awaited_once_with(tenant_id=context.tenant_id, case_id=case.id)
    cases.list_cases.assert_not_awaited()


async def test_model_invented_explicit_case_is_rejected_before_database(dependencies):
    context, intent, orders, _, _, case, _ = dependencies
    intent.case_id = case.id
    with pytest.raises(resolver.TargetResolutionError, match="明确提供"):
        await resolver.resolve_case_target(context, intent, "解释 TEST-ORDER")
    orders.get_by_order_no.assert_not_awaited()


async def test_missing_order_number_requests_clarification(dependencies):
    context, intent, orders, _, _, _, _ = dependencies
    intent.order_no = None
    with pytest.raises(resolver.TargetResolutionError, match="订单号") as error:
        await resolver.resolve_case_target(context, intent, "为什么异常")
    assert error.value.reply_type == "clarification"
    orders.get_by_order_no.assert_not_awaited()


async def test_unknown_or_foreign_order_is_not_disclosed(dependencies):
    context, intent, orders, cases, _, _, _ = dependencies
    orders.get_by_order_no.return_value = None
    with pytest.raises(resolver.TargetResolutionError, match="未找到该订单") as error:
        await resolver.resolve_case_target(context, intent, "解释 TEST-ORDER")
    assert error.value.reply_type == "error"
    cases.list_cases.assert_not_awaited()


@pytest.mark.parametrize("mismatch", [False, True])
async def test_explicit_case_must_belong_to_order_and_tenant(dependencies, mismatch):
    context, intent, _, cases, _, case, _ = dependencies
    intent.case_id = case.id
    if mismatch:
        case.order_id = uuid.uuid4()
    else:
        cases.get_by_id.return_value = None
    with pytest.raises(resolver.TargetResolutionError, match="匹配的订单和 Case") as error:
        await resolver.resolve_case_target(context, intent, f"TEST-ORDER {case.id}")
    assert error.value.reply_type == "error"


@pytest.mark.parametrize("count,reply_type", [(0, "answer"), (2, "clarification")])
async def test_absence_or_multiple_cases_never_default_to_latest(dependencies, count, reply_type):
    context, intent, _, cases, order, case, _ = dependencies
    cases.list_cases.return_value = [] if count == 0 else [
        case, SimpleNamespace(id=uuid.uuid4(), order_id=order.id),
    ]
    with pytest.raises(resolver.TargetResolutionError) as error:
        await resolver.resolve_case_target(context, intent, "解释 TEST-ORDER")
    assert error.value.reply_type == reply_type


@pytest.mark.parametrize("stage", ["order", "case"])
async def test_database_failure_is_not_converted_to_missing_target(dependencies, stage):
    context, intent, orders, cases, _, _, manager = dependencies
    call = orders.get_by_order_no if stage == "order" else cases.list_cases
    call.side_effect = TimeoutError("database unavailable")
    with pytest.raises(TimeoutError):
        await resolver.resolve_case_target(context, intent, "解释 TEST-ORDER")
    manager.__aexit__.assert_awaited_once()
