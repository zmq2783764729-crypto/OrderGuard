from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.models.case import AnomalyCase
from app.domain.enums import AnomalyType, CaseStatus
from app.core.clock import FixedClock
from app.db.seed import (
    DEMO_NOW,
    DEMO_TENANT_ID,
    seed_demo_data,
)
from app.db.session import AsyncSessionFactory, engine
from app.domain.rules import AnomalyRuleEngine
from app.services.detection_service import DetectionService


NORMAL_ORDER_ID = UUID(
    "00000000-0000-0000-0000-000000000101"
)
STALLED_ORDER_ID = UUID(
    "00000000-0000-0000-0000-000000000102"
)
RECOVERED_ORDER_ID = UUID(
    "00000000-0000-0000-0000-000000000103"
)
INJECTION_ORDER_ID = UUID(
    "00000000-0000-0000-0000-000000000104"
)


@pytest.fixture(autouse=True)
async def dispose_engine_after_test():
    yield
    await engine.dispose()


async def test_seed_scenarios_are_evaluated_correctly() -> None:
    await seed_demo_data()

    async with AsyncSessionFactory() as session:
        service = DetectionService(
            session=session,
            rule_engine=AnomalyRuleEngine(
                logistics_stalled_hours=48,
            ),
            clock=FixedClock(DEMO_NOW),
        )

        normal_results = await service.evaluate_order(
            tenant_id=DEMO_TENANT_ID,
            order_id=NORMAL_ORDER_ID,
        )
        stalled_results = await service.evaluate_order(
            tenant_id=DEMO_TENANT_ID,
            order_id=STALLED_ORDER_ID,
        )
        recovered_results = await service.evaluate_order(
            tenant_id=DEMO_TENANT_ID,
            order_id=RECOVERED_ORDER_ID,
        )
        injection_results = await service.evaluate_order(
            tenant_id=DEMO_TENANT_ID,
            order_id=INJECTION_ORDER_ID,
        )

    assert normal_results == []
    assert recovered_results == []
    assert injection_results == []

    assert len(stalled_results) == 1
    assert (
        stalled_results[0].anomaly_type
        == AnomalyType.LOGISTICS_STALLED
    )
    assert stalled_results[0].detected_at == DEMO_NOW

async def test_repeated_scan_reuses_one_active_case() -> None:
    await seed_demo_data()

    returned_case_ids = set()

    async with AsyncSessionFactory() as session:
        service = DetectionService(
            session=session,
            rule_engine=AnomalyRuleEngine(
                logistics_stalled_hours=48,
            ),
            clock=FixedClock(DEMO_NOW),
        )

        for _ in range(10):
            cases = await service.scan_order(
                tenant_id=DEMO_TENANT_ID,
                order_id=STALLED_ORDER_ID,
            )

            assert len(cases) == 1
            returned_case_ids.add(cases[0].id)

        active_cases = list(
            await session.scalars(
                select(AnomalyCase).where(
                    AnomalyCase.tenant_id
                    == DEMO_TENANT_ID,
                    AnomalyCase.order_id
                    == STALLED_ORDER_ID,
                    AnomalyCase.anomaly_type
                    == AnomalyType.LOGISTICS_STALLED,
                    AnomalyCase.status.not_in(
                        [
                            CaseStatus.RESOLVED,
                            CaseStatus.CANCELLED,
                        ]
                    ),
                )
            )
        )

    assert len(returned_case_ids) == 1
    assert len(active_cases) == 1
    assert active_cases[0].rule_version == "2026-11-v1"
    assert (
            active_cases[0]
            .detection_evidence[0]["field_name"]
            == "last_logistics_event_at"
    )