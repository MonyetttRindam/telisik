from fastapi import APIRouter, Query

from app.core.config import get_settings
from app.core.database import check_database_connection
from app.schemas.common import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    check_db: bool = Query(
        default=False,
        description="Set true untuk ikut memverifikasi koneksi PostgreSQL",
    ),
) -> HealthResponse:
    settings = get_settings()
    db_ok: bool | None = None
    db_error: str | None = None

    if check_db:
        db_ok, db_error = await check_database_connection()

    return HealthResponse(
        status="ok" if db_ok is not False else "degraded",
        app_name=settings.app_name,
        environment=settings.app_env,
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_configured=settings.is_llm_configured(),
        sandbox_provider=settings.sandbox_provider,
        sandbox_configured=settings.is_sandbox_configured(),
        storage_provider=settings.storage_provider,
        database_connected=db_ok,
        database_error=db_error,
    )
