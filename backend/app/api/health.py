import logging

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel

from app.agents.llm import list_catalog_models
from app.core.config import get_settings
from app.core.database import check_database_connection
from app.schemas.common import HealthResponse

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


class ModelOptionOut(BaseModel):
    provider: str
    model: str
    label: str
    tag: str
    available: bool


class ModelsCatalogResponse(BaseModel):
    default_provider: str
    default_model: str
    models: list[ModelOptionOut]


@router.get("/models", response_model=ModelsCatalogResponse)
async def get_available_models() -> ModelsCatalogResponse:
    settings = get_settings()
    return ModelsCatalogResponse(
        default_provider=settings.llm_provider,
        default_model=settings.llm_model,
        models=[ModelOptionOut(**item) for item in list_catalog_models()],
    )


@router.get("/health", response_model=HealthResponse)
async def health_check(
    response: Response,
    check_db: bool = Query(
        default=False,
        description="Set true untuk ikut memverifikasi koneksi PostgreSQL",
    ),
) -> HealthResponse:
    settings = get_settings()
    db_ok: bool | None = None
    db_error: str | None = None

    if check_db:
        db_ok, raw_db_error = await check_database_connection()
        if db_ok is False:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            logger.error("Health check DB gagal: %s", raw_db_error)
            db_error = (
                "Database connection unavailable."
                if settings.app_env == "production"
                else raw_db_error
            )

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
