import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, func

from app.agent.context import AgentContext
from app.core.clock import FixedClock
from app.db.models.case import AnomalyCase
from app.db.models.action_plan import ActionPlanVersion
from app.domain.enums import CaseStatus
from app.services import investigation_service as module
from tests.test_plan_approval_regression import session_factory, data, make_plan, NOW


async def prepare(factory, info):
    async with factory() as session:
        case = await session.get(AnomalyCase, info["case_id"])
        case.status = CaseStatus.DETECTED
        await session.commit()
    return AgentContext(case_id=info["case_id"], tenant_id=info["tenant_id"],
                        session_factory=factory, clock=FixedClock(NOW))


async def test_model_call_has_no_open_business_transaction_and_saves_once(session_factory, data, monkeypatch):
    context = await prepare(session_factory, data)
    async with session_factory() as session:
        async def generate(ctx):
            assert not session.in_transaction()
            async with session_factory() as reader:
                case = await reader.get(AnomalyCase, data["case_id"])
                assert case.status == CaseStatus.INVESTIGATING
                assert case.investigation_attempt_id is not None
            return make_plan()
        monkeypatch.setattr(module, "run_investigation", generate)
        result = await module.InvestigationService(session, context.clock).investigate(context, expected_version=1)
        assert result.version == 2
    async with session_factory() as session:
        case = await session.get(AnomalyCase, data["case_id"])
        assert case.status == CaseStatus.WAITING_APPROVAL
        assert case.investigation_attempt_id is None


async def test_model_failure_records_recoverable_business_failure(session_factory, data, monkeypatch):
    context = await prepare(session_factory, data)
    async def fail(ctx):
        raise TimeoutError("offline timeout")
    monkeypatch.setattr(module, "run_investigation", fail)
    async with session_factory() as session:
        with pytest.raises(TimeoutError):
            await module.InvestigationService(session, context.clock).investigate(context)
    async with session_factory() as session:
        case = await session.get(AnomalyCase, data["case_id"])
        assert case.status == CaseStatus.ESCALATED
        assert case.retry_count == 1
        assert case.investigation_attempt_id is None
        assert await session.scalar(select(func.count()).select_from(ActionPlanVersion).where(ActionPlanVersion.case_id == case.id)) == 1


async def test_concurrent_version_change_prevents_saving_stale_plan(session_factory, data, monkeypatch):
    context = await prepare(session_factory, data)
    async def generate(ctx):
        async with session_factory() as other:
            case = await other.get(AnomalyCase, data["case_id"])
            case.version += 1
            case.status = CaseStatus.ESCALATED
            await other.commit()
        return make_plan()
    monkeypatch.setattr(module, "run_investigation", generate)
    async with session_factory() as session:
        with pytest.raises(module.InvestigationConflict, match="过期"):
            await module.InvestigationService(session, context.clock).investigate(context)
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(ActionPlanVersion).where(ActionPlanVersion.case_id == data["case_id"])) == 1


async def test_stale_confirmation_does_not_call_model(session_factory, data, monkeypatch):
    context = await prepare(session_factory, data)
    from unittest.mock import AsyncMock
    generate = AsyncMock()
    monkeypatch.setattr(module, "run_investigation", generate)
    async with session_factory() as session:
        with pytest.raises(module.InvestigationConflict, match="重新确认"):
            await module.InvestigationService(session, context.clock).investigate(context, expected_version=999)
    generate.assert_not_awaited()


async def test_abandoned_attempt_is_recovered_without_new_plan(session_factory, data):
    context = await prepare(session_factory, data)
    async with session_factory() as session:
        case = await session.get(AnomalyCase, data["case_id"])
        case.status = CaseStatus.INVESTIGATING
        case.investigation_attempt_id = uuid.uuid4()
        case.investigation_started_at = datetime.now(timezone.utc) - timedelta(days=1)
        await session.commit()
        assert await module.InvestigationService(session, context.clock).recover_stale(context.tenant_id) == 1
        case = await session.get(AnomalyCase, data["case_id"])
        assert case.status == CaseStatus.ESCALATED
        assert case.investigation_attempt_id is None
