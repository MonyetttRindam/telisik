import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_storage
from app.core.config import get_settings
from app.core.database import get_db
from app.core.storage import StorageService
from app.models.dataset import Dataset
from app.models.user import User
from app.sandbox.base import SandboxRunner
from app.sandbox.factory import create_sandbox_runner
from app.schemas.common import DatasetOut
from app.services.analysis_runner import get_owned_session_or_none
from app.services.profiler import profile_dataset_in_sandbox, validate_dataset_upload

router = APIRouter(prefix="/sessions", tags=["datasets"])
logger = logging.getLogger(__name__)


def get_sandbox() -> SandboxRunner:
    return create_sandbox_runner()


@router.post(
    "/{session_id}/datasets",
    response_model=DatasetOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_dataset(
    session_id: UUID,
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
    sandbox: Annotated[SandboxRunner, Depends(get_sandbox)],
) -> Dataset:
    session = await get_owned_session_or_none(db, session_id, current_user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesi analisis tidak ditemukan.",
        )

    filename = Path(file.filename or "dataset.csv").name
    content_bytes = await file.read()

    try:
        validate_dataset_upload(filename, len(content_bytes))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    settings = get_settings()
    try:
        profile_res = await profile_dataset_in_sandbox(
            filename=filename,
            dataset_bytes=content_bytes,
            sandbox=sandbox,
            timeout_seconds=settings.sandbox_timeout_seconds,
        )
    except Exception as exc:
        logger.exception("Gagal memprofilkan dataset '%s'", filename)
        detail_msg = str(exc).strip() or type(exc).__name__
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Dataset gagal diprofilkan: {detail_msg}",
        ) from exc

    object_path = f"sessions/{session.id}/datasets/{uuid4()}_{filename}"
    content_type = file.content_type or "application/octet-stream"
    stored_path = await storage.upload_bytes(object_path, content_bytes, content_type=content_type)

    dataset = Dataset(
        session_id=session.id,
        filename=filename,
        storage_path=stored_path,
        file_size=len(content_bytes),
        row_count=profile_res.row_count,
        column_count=profile_res.column_count,
        profile_json=profile_res.profile_json,
    )
    db.add(dataset)
    session.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(dataset)
    return dataset
