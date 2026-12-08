import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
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


class DatasetUploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    file_size: int = Field(ge=1)


class DatasetUploadUrlResponse(BaseModel):
    mode: Literal["direct", "proxy"]
    upload_url: str | None = None
    storage_path: str


class DatasetCompleteRequest(BaseModel):
    storage_path: str = Field(min_length=1, max_length=500)
    filename: str = Field(min_length=1, max_length=255)


def get_sandbox() -> SandboxRunner:
    return create_sandbox_runner()


@router.post(
    "/{session_id}/datasets/upload-url",
    response_model=DatasetUploadUrlResponse,
)
async def create_dataset_upload_url(
    session_id: UUID,
    body: DatasetUploadUrlRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> DatasetUploadUrlResponse:
    """Buat presigned upload URL agar file besar (>4.5 MB s/d 20 MB) langsung ke Supabase Storage."""
    session = await get_owned_session_or_none(db, session_id, current_user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesi analisis tidak ditemukan.",
        )

    filename = Path(body.filename).name or "dataset.csv"
    try:
        validate_dataset_upload(filename, body.file_size)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    object_path = f"sessions/{session.id}/datasets/{uuid4()}_{filename}"
    try:
        upload_url = await storage.create_signed_upload_url(object_path)
    except Exception as exc:
        logger.exception("Gagal membuat signed upload URL untuk '%s'", filename)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gagal menyiapkan tiket upload ke storage.",
        ) from exc

    if upload_url:
        return DatasetUploadUrlResponse(
            mode="direct",
            upload_url=upload_url,
            storage_path=object_path,
        )
    return DatasetUploadUrlResponse(
        mode="proxy",
        upload_url=None,
        storage_path=object_path,
    )


@router.post(
    "/{session_id}/datasets/complete",
    response_model=DatasetOut,
    status_code=status.HTTP_201_CREATED,
)
async def complete_direct_dataset_upload(
    session_id: UUID,
    body: DatasetCompleteRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
    sandbox: Annotated[SandboxRunner, Depends(get_sandbox)],
) -> Dataset:
    """Setelah file diunggah langsung ke Supabase Storage, profilkan di sandbox dan simpan metadata."""
    session = await get_owned_session_or_none(db, session_id, current_user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesi analisis tidak ditemukan.",
        )

    expected_prefix = f"sessions/{session.id}/datasets/"
    clean_path = body.storage_path.lstrip("/")
    if not clean_path.startswith(expected_prefix) or ".." in clean_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path storage dataset tidak valid untuk sesi ini.",
        )

    filename = Path(body.filename).name or "dataset.csv"
    try:
        content_bytes = await storage.download_bytes(clean_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File dataset tidak ditemukan di storage. Coba unggah ulang.",
        ) from exc

    try:
        validate_dataset_upload(filename, len(content_bytes))
    except ValueError as exc:
        await _cleanup_storage_best_effort(storage, clean_path)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    settings = get_settings()
    try:
        profile_res = await profile_dataset_in_sandbox(
            filename=filename,
            dataset_bytes=content_bytes,
            sandbox=sandbox,
            timeout_seconds=max(settings.sandbox_timeout_seconds, 60),
        )
    except Exception as exc:
        logger.exception("Gagal memprofilkan dataset direct-upload '%s'", filename)
        await _cleanup_storage_best_effort(storage, clean_path)
        detail_msg = str(exc).strip() or type(exc).__name__
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Dataset gagal diprofilkan: {detail_msg}",
        ) from exc

    dataset = Dataset(
        session_id=session.id,
        filename=filename,
        storage_path=clean_path,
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
            timeout_seconds=max(settings.sandbox_timeout_seconds, 60),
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


async def _cleanup_storage_best_effort(storage: StorageService, object_path: str) -> None:
    try:
        await storage.delete(object_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gagal membersihkan file storage '%s': %s", object_path, exc)
