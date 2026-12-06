"""M0 database regressions: no model calls and no committed test data."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent.schemas import ActionPlan
from app.api.schemas.approval import ApprovalRequest
from app.core.clock import FixedClock
from app.core.config import get_settings
from app.db.models.action_plan import ActionPlanVersion
from app.db.models.approval import Approval
from app.db.models.case import AnomalyCase
from app.db.models.execution import ActionExecution
from app.db.models.order import Order
from app.db.repositories.execution_repository import ExecutionRepository
from app.db.repositories.plan_repository import PlanRepository
from app.domain.enums import AnomalyType, CaseStatus, RiskLevel
from app.domain.plan_hash import calculate_plan_hash
from app.domain.plan_validator import PlanValidator
from app.services.approval_service import ApprovalConflict, ApprovalService
from app.services.execution_service import ExecutionConflict, ExecutionService


NOW = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)


def make_plan(**updates):
    payload = {
        "anomaly_type": "LOGISTICS_STALLED",
        "anomaly_still_active": True,
        "diagnosis": "物流停滞，需要通知客户",
        "risk_level": "MEDIUM",
        "actions": [{
            "action_type": "SEND_CUSTOMER_NOTIFICATION",
            "reason": "告知客户物流延迟",
            "notification_template": "LOGISTICS_DELAY_NOTICE",
        }],
        "requires_approval": True,
        "next_check_at": NOW + timedelta(hours=12),
    }
    return ActionPlan.model_validate({**payload, **updates})


async def save_plan(session, data, plan=None):
    plan = plan or make_plan()
    return await PlanRepository(session).save_version(
        tenant_id=data["tenant_id"],
        case_id=data["case_id"],
        plan=plan,
        validation=PlanValidator().validate(
            plan=plan,
            case_anomaly_type=AnomalyType.LOGISTICS_STALLED,
            now=NOW,
        ),
    )


@pytest.fixture
async def session_factory():
    # Service commit/rollback operates on savepoints inside this outer transaction.
    # Even assertions failing after a service commit cannot leak fixture rows.
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                yield async_sessionmaker(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.fixture
async def data(session_factory):
    result = {name: uuid.uuid4() for name in ("tenant_id", "order_id", "case_id")}
    async with session_factory() as session:
        session.add(Order(
            id=result["order_id"], tenant_id=result["tenant_id"],
            order_no=f"TEST-{uuid.uuid4().hex}", status="SHIPPED",
            total_amount=Decimal("100.00"),
            paid_at=NOW - timedelta(hours=96), shipped_at=NOW - timedelta(hours=72),
        ))
        await session.flush()
        session.add(AnomalyCase(
            id=result["case_id"], tenant_id=result["tenant_id"],
            order_id=result["order_id"], anomaly_type=AnomalyType.LOGISTICS_STALLED,
            status=CaseStatus.WAITING_APPROVAL, risk_level=RiskLevel.MEDIUM,
            rule_version="test-v1", detected_at=NOW,
        ))
        await session.flush()
        plan = await save_plan(session, result)
        result.update(plan_id=plan.id, plan_hash=plan.plan_hash)
        await session.commit()
    return result


def approval_request(data):
    return ApprovalRequest(
        plan_id=data["plan_id"], plan_hash=data["plan_hash"], comment="同意执行测试计划",
    )


async def approve(session, data, **kwargs):
    return await ApprovalService(session, kwargs.pop("clock", FixedClock(NOW))).approve(
        tenant_id=kwargs.pop("tenant_id", data["tenant_id"]),
        case_id=data["case_id"],
        request=kwargs.pop("request", approval_request(data)),
        actor_id="TEST:operator", actor_role=kwargs.pop("actor_role", "OPERATOR"),
        **kwargs,
    )


async def test_plan_versions_and_validation_survive_reload(session_factory, data):
    plan = make_plan(diagnosis="第二版计划")
    async with session_factory() as session:
        second = await save_plan(session, data, plan)
        assert second.version == 2
        second_id = second.id
        await session.commit()
    async with session_factory() as session:
        latest = await PlanRepository(session).get_latest_for_case(
            data["tenant_id"], data["case_id"],
        )
        assert latest.id == second_id
        assert latest.plan_json == plan.model_dump(mode="json")
        assert latest.plan_hash == calculate_plan_hash(plan)
        assert latest.is_valid is True
        assert latest.requires_approval is True
        assert latest.validation_errors == []
        first = await session.get(ActionPlanVersion, data["plan_id"])
        assert first.version == 1
        assert first.plan_json["diagnosis"] != latest.plan_json["diagnosis"]
        assert await PlanRepository(session).get_latest_for_case(
            uuid.uuid4(), data["case_id"],
        ) is None


async def test_plan_save_rejects_foreign_tenant(session_factory, data):
    async with session_factory() as session:
        with pytest.raises(LookupError, match="Case不存在"):
            await save_plan(session, {**data, "tenant_id": uuid.uuid4()})


async def test_approval_is_persisted_with_state_transition(session_factory, data):
    async with session_factory() as session:
        approval = await approve(session, data)
        approval_id = approval.id
    async with session_factory() as session:
        approval = await session.get(Approval, approval_id)
        case = await session.get(AnomalyCase, data["case_id"])
        assert approval.plan_id == data["plan_id"]
        assert approval.plan_hash == data["plan_hash"]
        assert approval.decision == "APPROVED"
        assert approval.actor_id == "TEST:operator"
        assert case.status == CaseStatus.EXECUTING
        assert case.version == 2
        with pytest.raises(ApprovalConflict, match="待审批状态"):
            await approve(session, data)
    async with session_factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.case_id == data["case_id"])
        ) == 1


@pytest.mark.parametrize("scenario,exception,message", [
    ("wrong_hash", ApprovalConflict, "哈希不一致"),
    ("wrong_plan", ApprovalConflict, "不是当前版本"),
    ("stale_plan", ApprovalConflict, "不是当前版本"),
    ("tampered", ApprovalConflict, "内容与保存的哈希不一致"),
    ("invalid_schema", ApprovalConflict, "格式无效"),
    ("invalid_plan", ApprovalConflict, "未通过业务校验"),
    ("missing_information", ApprovalConflict, "信息不完整"),
    ("expired", ApprovalConflict, "复查时间"),
    ("policy_changed", ApprovalConflict, "未知通知模板"),
    ("escalation_forbidden", ApprovalConflict, "尚未满足升级人工条件"),
    ("wrong_state", ApprovalConflict, "待审批状态"),
    ("wrong_role", PermissionError, "没有审批权限"),
    ("high_risk", PermissionError, "主管审批"),
    ("foreign_tenant", LookupError, "Case不存在"),
])
async def test_rejected_approval_has_no_side_effects(
    session_factory, data, scenario, exception, message,
):
    kwargs = {}
    expected_status = CaseStatus.WAITING_APPROVAL
    async with session_factory() as session:
        saved = await session.get(ActionPlanVersion, data["plan_id"])
        payload = dict(saved.plan_json)
        if scenario == "wrong_hash":
            kwargs["request"] = approval_request({**data, "plan_hash": "0" * 64})
        elif scenario == "wrong_plan":
            kwargs["request"] = approval_request({**data, "plan_id": uuid.uuid4()})
        elif scenario == "stale_plan":
            await save_plan(session, data, make_plan(diagnosis="更新后的计划"))
        elif scenario == "tampered":
            saved.plan_json = {**payload, "diagnosis": "被篡改的内容"}
        elif scenario == "invalid_schema":
            saved.plan_json = {"diagnosis": "不完整 JSON"}
        elif scenario == "invalid_plan":
            saved.is_valid = False
        elif scenario == "wrong_state":
            case = await session.get(AnomalyCase, data["case_id"])
            expected_status = case.status = CaseStatus.DETECTED
        elif scenario == "wrong_role":
            kwargs["actor_role"] = "VIEWER"
        elif scenario == "foreign_tenant":
            kwargs["tenant_id"] = uuid.uuid4()
        elif scenario == "expired":
            kwargs["clock"] = FixedClock(NOW + timedelta(days=1))
        else:
            if scenario == "missing_information":
                payload["missing_information"] = ["需核实承运商"]
            elif scenario == "high_risk":
                payload["risk_level"] = "HIGH"
            elif scenario == "policy_changed":
                payload["actions"] = [{
                    **payload["actions"][0], "notification_template": "RETIRED_TEMPLATE",
                }]
            elif scenario == "escalation_forbidden":
                payload["actions"] = [{
                    "action_type": "ESCALATE_TO_HUMAN", "reason": "历史升级动作",
                }]
            updated = ActionPlan.model_validate(payload)
            saved.plan_json = updated.model_dump(mode="json")
            saved.plan_hash = calculate_plan_hash(updated)
            kwargs["request"] = approval_request({**data, "plan_hash": saved.plan_hash})
        await session.commit()
    async with session_factory() as session:
        with pytest.raises(exception, match=message):
            await approve(session, data, **kwargs)
    async with session_factory() as session:
        case = await session.get(AnomalyCase, data["case_id"])
        assert case.status == expected_status
        assert case.version == 1
        assert await session.scalar(
            select(func.count()).select_from(Approval).where(Approval.case_id == data["case_id"])
        ) == 0


async def test_supervisor_can_approve_high_risk_plan(session_factory, data):
    async with session_factory() as session:
        saved = await save_plan(session, data, make_plan(risk_level="HIGH"))
        request = approval_request({**data, "plan_id": saved.id, "plan_hash": saved.plan_hash})
        await session.commit()
        approval = await approve(session, data, request=request, actor_role="SUPERVISOR")
        assert approval.decision == "APPROVED"


async def test_execution_claim_is_idempotent_and_keeps_actions_distinct(session_factory, data):
    async with session_factory() as session:
        repository = ExecutionRepository(session)
        action = make_plan().actions[0]
        first, key = await repository.claim_execution(
            data["case_id"], data["plan_id"], 0, action,
        )
        await session.commit()
    async with session_factory() as session:
        repository = ExecutionRepository(session)
        duplicate, duplicate_key = await repository.claim_execution(
            data["case_id"], data["plan_id"], 0, action,
        )
        second, second_key = await repository.claim_execution(
            data["case_id"], data["plan_id"], 1, action,
        )
        assert first is not None
        assert duplicate is None
        assert key == duplicate_key
        assert second is not None and second != first
        assert second_key != key
        row = await session.get(ActionExecution, first)
        assert row.status == "RUNNING"
        assert row.attempt_count == 1
        assert row.request_json == action.model_dump(mode="json")


async def test_execution_revalidates_approved_content_and_time(session_factory, data):
    async with session_factory() as session:
        approval = await approve(session, data)
        approval_id = approval.id
    async with session_factory() as session:
        service = ExecutionService(session, FixedClock(NOW))
        case, saved, plan = await service._load_approved_plan(
            data["tenant_id"], data["case_id"], approval_id,
        )
        assert case.status == CaseStatus.EXECUTING
        assert saved.id == data["plan_id"]
        assert calculate_plan_hash(plan) == data["plan_hash"]
        with pytest.raises(ExecutionConflict, match="复查时间"):
            await ExecutionService(session, FixedClock(NOW + timedelta(days=1)))._load_approved_plan(
                data["tenant_id"], data["case_id"], approval_id,
            )
        saved.plan_json = {**saved.plan_json, "diagnosis": "批准后被篡改"}
        await session.flush()
        with pytest.raises(ExecutionConflict, match="与审批时不一致"):
            await service._load_approved_plan(data["tenant_id"], data["case_id"], approval_id)
