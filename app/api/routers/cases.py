import uuid

from fastapi import APIRouter, HTTPException, Query
from app.api.schemas.approval import ApprovalRequest, ApprovalResponse
from app.core.clock import SystemClock
from app.core.config import get_settings
from app.services.approval_service import ApprovalConflict, ApprovalService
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

@router.post(
    "/{case_id}/approve",
    response_model=ApprovalResponse,
    status_code=201,
)
async def approve_case(
    case_id: uuid.UUID,
    request: ApprovalRequest,
    session: DbSession,
):
    settings = get_settings()

    if settings.app_env not in {"local", "test"}:
        raise HTTPException(
            status_code=503,
            detail="演示审批身份仅限local或test环境使用",
        )

    service = ApprovalService(
        session=session,
        clock=SystemClock(),
    )

    try:
        return await service.approve(
            tenant_id=DEMO_TENANT_ID,
            case_id=case_id,
            request=request,
            actor_id="DEMO:operator",
            actor_role="OPERATOR",
        )
    except ApprovalConflict as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        ) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        ) from exc