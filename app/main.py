from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.api.routers.cases import router as cases_router
from app.api.routers.health import router as health_router
from app.core.config import get_settings
from app.api.routers.conversations import router as conversations_router
from app.services.conversation_service import ConversationNotFound
from app.integrations.business_gateway import BusinessReadError
from app.services.investigation_service import InvestigationConflict
from app.domain.state_machine import InvalidCaseTransition


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.settings = settings
    from app.runtime import application_runtime
    from app.db.session import engine
    try:
        async with application_runtime() as runtime:
            app.state.runtime = runtime
            yield
    finally:
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(cases_router, prefix="/api/v1")
    app.include_router(conversations_router, prefix="/api/v1")
    web_root = Path(__file__).resolve().parent / "web"
    app.mount("/assets", StaticFiles(directory=web_root), name="web-assets")

    @app.get("/", include_in_schema=False)
    async def frontend():
        return FileResponse(web_root / "index.html", headers={"Cache-Control": "no-cache"})

    @app.exception_handler(ConversationNotFound)
    async def missing(request: Request, exc):
        return JSONResponse(status_code=404, content={"detail": "会话不存在"})

    @app.exception_handler(BusinessReadError)
    async def unavailable(request: Request, exc):
        return JSONResponse(status_code=503, content={"detail": "MCP 业务查询暂时不可用"})

    @app.exception_handler(ValueError)
    async def conflict(request: Request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(TimeoutError)
    async def timeout(request: Request, exc):
        return JSONResponse(status_code=504, content={"detail": "请求超时，请稍后重试"})

    @app.exception_handler(LookupError)
    async def missing_object(request: Request, exc):
        return JSONResponse(status_code=404, content={"detail": "未找到授权范围内的业务对象"})
    return app


app = create_app()
