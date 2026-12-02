import uuid

from fastapi import APIRouter, HTTPException, Query

from app.api.dependencies import DbSession
from app.api.schemas.case import CaseResponse
from app.db.repositories.case_repository import CaseRepository
from app.db.seed import DEMO_TENANT_ID
from app.domain.enums import CaseStatus


router = APIRouter(prefix="/cases", tags=["cases"])


@router.get("", response_model=list[CaseResponse])
async def list_cases(
    session: DbSession,
    status: CaseStatus | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    repository = CaseRepository(session)
    return await repository.list_cases(
        tenant_id=DEMO_TENANT_ID,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get("/{case_id}", response_model=CaseResponse)
async def get_case(
    case_id: uuid.UUID,
    session: DbSession,
):
    repository = CaseRepository(session)
    case = await repository.get_by_id(
        tenant_id=DEMO_TENANT_ID,
        case_id=case_id,
    )

    if case is None:
        raise HTTPException(status_code=404, detail="Case不存在")

    return case