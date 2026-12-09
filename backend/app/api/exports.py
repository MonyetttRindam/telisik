import logging
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, get_storage
from app.core.database import get_db
from app.core.storage import StorageService
from app.models.enums import ExportFormat
from app.models.export import Export
from app.models.message import Message
from app.models.session import AnalysisSession
from app.models.user import User
from app.schemas.common import ExportCreateRequest, ExportOut
from app.services.exporter import (
    ExportOptions,
    generate_ipynb_bytes,
    generate_pdf_bytes,
    slugify_filename,
)

router = APIRouter(tags=["exports"])
logger = logging.getLogger(__name__)


@router.post(
    "/sessions/{session_id}/exports",
    response_model=ExportOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_session_export(
    session_id: UUID,
    body: ExportCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> ExportOut:
    stmt = (
        select(AnalysisSession)
        .where(
            AnalysisSession.id == session_id,
            AnalysisSession.user_id == current_user.id,
        )
        .options(
            selectinload(AnalysisSession.datasets),
            selectinload(AnalysisSession.messages).selectinload(Message.agent_steps),
        )
    )
    res = await db.execute(stmt)
    session = res.scalar_one_or_none()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesi analisis tidak ditemukan.",
        )

    latest_dataset = (
        max(session.datasets, key=lambda d: d.uploaded_at) if session.datasets else None
    )

    async def load_chart(chart_path: str) -> bytes | None:
        try:
            return await storage.download_bytes(chart_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gagal memuat grafik '%s' saat export: %s", chart_path, exc)
            return None

    options = ExportOptions(
        include_code=body.include_code,
        include_charts=body.include_charts,
        include_mentor=body.include_mentor,
    )

    if body.format == ExportFormat.IPYNB:
        file_bytes = await generate_ipynb_bytes(
            session=session,
            dataset=latest_dataset,
            messages=list(session.messages),
            load_chart=load_chart,
            options=options,
        )
        ext = "ipynb"
        content_type = "application/x-ipynb+json"
    else:
        file_bytes = await generate_pdf_bytes(
            session=session,
            dataset=latest_dataset,
            messages=list(session.messages),
            load_chart=load_chart,
            options=options,
        )
        ext = "pdf"
        content_type = "application/pdf"

    export_id = uuid4()
    slug = slugify_filename(session.title)
    object_path = f"sessions/{session.id}/exports/{export_id}_{slug}.{ext}"
    stored_path = await storage.upload_bytes(object_path, file_bytes, content_type=content_type)

    export_row = Export(
        id=export_id,
        session_id=session.id,
        format=body.format,
        file_path=stored_path,
    )
    db.add(export_row)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        try:
            await storage.delete(stored_path)
        except Exception as cleanup_exc:  # noqa: BLE001
            logger.warning("Gagal membersihkan file export '%s': %s", stored_path, cleanup_exc)
        raise
    await db.refresh(export_row)

    # Untuk Supabase Storage, berikan direct signed download URL agar export >4,5 MB lolos limit Vercel
    direct_download_url: str | None = None
    try:
        candidate_url = await storage.get_download_url(stored_path, expires_in=900)
        if candidate_url.startswith(("http://", "https://")):
            sep = "&" if "?" in candidate_url else "?"
            direct_download_url = f"{candidate_url}{sep}download=telisik_{slug}.{ext}"
    except Exception as sign_exc:  # noqa: BLE001
        logger.warning("Gagal membuat direct download URL export '%s': %s", stored_path, sign_exc)

    return ExportOut(
        id=export_row.id,
        session_id=export_row.session_id,
        format=export_row.format,
        file_path=export_row.file_path,
        download_url=f"/api/exports/{export_row.id}/download",
        direct_download_url=direct_download_url,
        created_at=export_row.created_at,
    )


@router.get("/exports/{export_id}/download")
async def download_export(
    export_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> Response:
    stmt = (
        select(Export)
        .join(AnalysisSession, Export.session_id == AnalysisSession.id)
        .where(
            Export.id == export_id,
            AnalysisSession.user_id == current_user.id,
        )
        .options(selectinload(Export.session))
    )
    res = await db.execute(stmt)
    export_row = res.scalar_one_or_none()
    if export_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File export tidak ditemukan.",
        )

    try:
        file_bytes = await storage.download_bytes(export_row.file_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File fisik hasil export tidak tersedia di storage.",
        ) from exc

    slug = slugify_filename(export_row.session.title)
    if export_row.format == ExportFormat.IPYNB:
        filename = f"telisik_{slug}.ipynb"
        media_type = "application/x-ipynb+json"
    else:
        filename = f"telisik_{slug}.pdf"
        media_type = "application/pdf"

    return Response(
        content=file_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
