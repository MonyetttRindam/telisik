import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.api.deps import get_current_user, get_storage
from app.core.database import get_db
from app.core.storage import StorageService
from app.models.agent_step import AgentStep
from app.models.dataset import Dataset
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


def _extract_latest_chart_path(session: AnalysisSession) -> str | None:
    for msg in reversed(session.messages):
        for step in reversed(msg.agent_steps):
            if step.chart_path:
                return step.chart_path
    return None


def _build_session_summary_sync(
    session: AnalysisSession,
    preview_chart_url: str | None = None,
) -> SessionSummaryOut:
    latest_dataset = (
        max(
            enumerate(session.datasets),
            key=lambda pair: (pair[1].uploaded_at, pair[0]),
        )[1]
        if session.datasets
        else None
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
    include_previews: Annotated[bool, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SessionSummaryOut]:
    load_options: list = [
        selectinload(AnalysisSession.datasets).options(defer(Dataset.profile_json)),
    ]
    if include_previews:
        load_options.append(
            selectinload(AnalysisSession.messages)
            .load_only(Message.id, Message.session_id, Message.created_at)
            .selectinload(Message.agent_steps)
            .load_only(
                AgentStep.id,
                AgentStep.message_id,
                AgentStep.step_order,
                AgentStep.attempt,
                AgentStep.created_at,
                AgentStep.chart_path,
            )
        )

    stmt = (
        select(AnalysisSession)
        .where(AnalysisSession.user_id == current_user.id)
        .options(*load_options)
        .order_by(AnalysisSession.updated_at.desc())
    )
    if not (q and q.strip()):
        stmt = stmt.offset(offset).limit(limit)

    res = await db.execute(stmt)
    sessions = list(res.scalars().all())

    if q and q.strip():
        needle = q.strip().lower()
        sessions = [
            s
            for s in sessions
            if needle in s.title.lower()
            or any(needle in ds.filename.lower() for ds in s.datasets)
        ][offset : offset + limit]

    if not include_previews:
        return [_build_session_summary_sync(s, preview_chart_url=None) for s in sessions]

    chart_paths_by_session: dict[UUID, str] = {}
    for s in sessions:
        latest_chart = _extract_latest_chart_path(s)
        if latest_chart:
            chart_paths_by_session[s.id] = latest_chart

    signed_map = await storage.get_download_urls_batch(list(chart_paths_by_session.values()))
    return [
        _build_session_summary_sync(
            s,
            preview_chart_url=(
                signed_map.get(chart_paths_by_session[s.id].lstrip("/"))
                or signed_map.get(chart_paths_by_session[s.id])
                if s.id in chart_paths_by_session
                else None
            ),
        )
        for s in sessions
    ]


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

    all_chart_paths = [
        step.chart_path
        for msg in session.messages
        for step in msg.agent_steps
        if step.chart_path
    ]
    signed_map = await storage.get_download_urls_batch(all_chart_paths)

    messages_out: list[MessageOut] = []
    for msg in session.messages:
        steps_out: list[AgentStepOut] = []
        for step in msg.agent_steps:
            chart_url = (
                signed_map.get(step.chart_path.lstrip("/")) or signed_map.get(step.chart_path)
                if step.chart_path
                else None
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
            selectinload(AnalysisSession.datasets).options(defer(Dataset.profile_json)),
            selectinload(AnalysisSession.messages)
            .load_only(Message.id, Message.session_id, Message.created_at)
            .selectinload(Message.agent_steps)
            .load_only(
                AgentStep.id,
                AgentStep.message_id,
                AgentStep.step_order,
                AgentStep.attempt,
                AgentStep.created_at,
                AgentStep.chart_path,
            ),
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

    latest_chart = _extract_latest_chart_path(session)
    preview_url: str | None = None
    if latest_chart:
        signed_map = await storage.get_download_urls_batch([latest_chart])
        preview_url = signed_map.get(latest_chart.lstrip("/")) or signed_map.get(latest_chart)

    return _build_session_summary_sync(session, preview_chart_url=preview_url)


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
            selectinload(AnalysisSession.datasets).options(defer(Dataset.profile_json)),
            selectinload(AnalysisSession.exports),
            selectinload(AnalysisSession.messages)
            .load_only(Message.id, Message.session_id)
            .selectinload(Message.agent_steps)
            .load_only(AgentStep.id, AgentStep.message_id, AgentStep.chart_path),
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

    # Best-effort bulk hapus file fisik dari object storage / lokal
    if paths_to_delete:
        await storage.delete_many(paths_to_delete)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
