import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, get_storage
from app.core.database import get_db
from app.core.storage import StorageService
from app.models.message import Message
from app.models.session import AnalysisSession
from app.models.user import User
from app.schemas.common import (
    AgentStepOut,
    DatasetOut,
    MessageOut,
    SessionCreateRequest,
    SessionDetailOut,
    SessionSummaryOut,
    SessionUpdateRequest,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])
logger = logging.getLogger(__name__)


async def _build_session_summary(
    session: AnalysisSession, storage: StorageService
) -> SessionSummaryOut:
    latest_dataset = (
        max(session.datasets, key=lambda d: d.uploaded_at) if session.datasets else None
    )

    latest_chart_path: str | None = None
    for msg in reversed(session.messages):
        for step in reversed(msg.agent_steps):
            if step.chart_path:
                latest_chart_path = step.chart_path
                break
        if latest_chart_path:
            break

    preview_chart_url = (
        await storage.get_download_url(latest_chart_path) if latest_chart_path else None
    )

    return SessionSummaryOut(
        id=session.id,
        title=session.title,
        mentor_mode=session.mentor_mode,
        created_at=session.created_at,
        updated_at=session.updated_at,
        dataset_filename=latest_dataset.filename if latest_dataset else None,
        dataset_row_count=latest_dataset.row_count if latest_dataset else None,
        preview_chart_url=preview_chart_url,
    )


@router.get("", response_model=list[SessionSummaryOut])
async def list_sessions(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[SessionSummaryOut]:
    stmt = (
        select(AnalysisSession)
        .where(AnalysisSession.user_id == current_user.id)
        .options(
            selectinload(AnalysisSession.datasets),
            selectinload(AnalysisSession.messages).selectinload(Message.agent_steps),
        )
        .order_by(AnalysisSession.updated_at.desc())
    )
    res = await db.execute(stmt)
    sessions = list(res.scalars().all())

    if q and q.strip():
        needle = q.strip().lower()
        sessions = [
            s
            for s in sessions
            if needle in s.title.lower()
            or any(needle in ds.filename.lower() for ds in s.datasets)
        ]

    return [await _build_session_summary(s, storage) for s in sessions]


@router.post("", response_model=SessionSummaryOut, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: SessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SessionSummaryOut:
    session = AnalysisSession(
        user_id=current_user.id,
        title=body.title.strip(),
        mentor_mode=body.mentor_mode,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)

    return SessionSummaryOut(
        id=session.id,
        title=session.title,
        mentor_mode=session.mentor_mode,
        created_at=session.created_at,
        updated_at=session.updated_at,
        dataset_filename=None,
        dataset_row_count=None,
        preview_chart_url=None,
    )


@router.get("/{session_id}", response_model=SessionDetailOut)
async def get_session_detail(
    session_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> SessionDetailOut:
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

    messages_out: list[MessageOut] = []
    for msg in session.messages:
        steps_out: list[AgentStepOut] = []
        for step in msg.agent_steps:
            chart_url = (
                await storage.get_download_url(step.chart_path) if step.chart_path else None
            )
            steps_out.append(
                AgentStepOut(
                    id=step.id,
                    message_id=step.message_id,
                    step_order=step.step_order,
                    agent=step.agent,
                    code=step.code,
                    output_text=step.output_text,
                    chart_path=step.chart_path,
                    chart_url=chart_url,
                    status=step.status,
                    attempt=step.attempt,
                    duration_ms=step.duration_ms,
                    created_at=step.created_at,
                )
            )
        messages_out.append(
            MessageOut(
                id=msg.id,
                session_id=msg.session_id,
                role=msg.role,
                content=msg.content,
                created_at=msg.created_at,
                agent_steps=steps_out,
            )
        )

    datasets_sorted = sorted(session.datasets, key=lambda d: d.uploaded_at, reverse=True)
    return SessionDetailOut(
        id=session.id,
        title=session.title,
        mentor_mode=session.mentor_mode,
        created_at=session.created_at,
        updated_at=session.updated_at,
        datasets=[DatasetOut.model_validate(d) for d in datasets_sorted],
        messages=messages_out,
    )


@router.patch("/{session_id}", response_model=SessionSummaryOut)
async def update_session(
    session_id: UUID,
    body: SessionUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> SessionSummaryOut:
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

    if body.title is not None:
        session.title = body.title.strip()
    if body.mentor_mode is not None:
        session.mentor_mode = body.mentor_mode
    session.updated_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(session)
    return await _build_session_summary(session, storage)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
) -> Response:
    stmt = (
        select(AnalysisSession)
        .where(
            AnalysisSession.id == session_id,
            AnalysisSession.user_id == current_user.id,
        )
        .options(
            selectinload(AnalysisSession.datasets),
            selectinload(AnalysisSession.exports),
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

    # Kumpulkan seluruh path file di storage sebelum menghapus baris DB
    paths_to_delete: list[str] = [ds.storage_path for ds in session.datasets]
    paths_to_delete.extend(exp.file_path for exp in session.exports)
    for msg in session.messages:
        for step in msg.agent_steps:
            if step.chart_path:
                paths_to_delete.append(step.chart_path)

    await db.delete(session)
    await db.commit()

    # Best-effort hapus file fisik dari object storage / lokal
    for path in paths_to_delete:
        try:
            await storage.delete(path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gagal menghapus file storage '%s': %s", path, exc)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
