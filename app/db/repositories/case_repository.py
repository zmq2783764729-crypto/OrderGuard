import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.case import AnomalyCase
from app.domain.enums import CaseStatus


class CaseRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(
        self,
        tenant_id: uuid.UUID,
        case_id: uuid.UUID,
    ) -> AnomalyCase | None:
        statement = select(AnomalyCase).where(
            AnomalyCase.tenant_id == tenant_id,
            AnomalyCase.id == case_id,
        )

        return await self.session.scalar(statement)

    async def list_cases(
        self,
        tenant_id: uuid.UUID,
        status: CaseStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AnomalyCase]:
        statement = select(AnomalyCase).where(
            AnomalyCase.tenant_id == tenant_id,
        )

        if status is not None:
            statement = statement.where(
                AnomalyCase.status == status,
            )

        statement = (
            statement
            .order_by(AnomalyCase.detected_at.desc())
            .limit(limit)
            .offset(offset)
        )

        result = await self.session.scalars(statement)
        return list(result)