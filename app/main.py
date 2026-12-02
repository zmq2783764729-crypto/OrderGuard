from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routers.cases import router as cases_router
from app.api.routers.health import router as health_router
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.settings = settings
    yield


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(cases_router, prefix="/api/v1")
    return app


app = create_app()
