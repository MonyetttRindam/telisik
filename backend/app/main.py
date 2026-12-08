from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.datasets import router as datasets_router
from app.api.exports import router as exports_router
from app.api.files import router as files_router
from app.api.health import router as health_router
from app.api.messages import router as messages_router
from app.api.sessions import router as sessions_router
from app.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        description="Backend API & Multi-Agent Orchestrator untuk Telisik (AI Data Analyst Agent)",
        version="0.1.0",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health_router, prefix="/api")
    application.include_router(auth_router, prefix="/api")
    application.include_router(sessions_router, prefix="/api")
    application.include_router(files_router, prefix="/api")
    application.include_router(datasets_router, prefix="/api")
    application.include_router(messages_router, prefix="/api")
    application.include_router(exports_router, prefix="/api")

    @application.get("/", tags=["health"])
    async def root() -> dict[str, str]:
        return {
            "service": settings.app_name,
            "status": "ok",
            "health": "/api/health",
            "docs": "/docs",
        }

    return application


app = create_app()
