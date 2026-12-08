from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.llm import create_chat_model, validate_requested_model
from app.api.deps import get_current_user, get_storage
from app.core.database import get_db
from app.core.storage import StorageService
from app.models.dataset import Dataset
from app.models.user import User
from app.sandbox.base import SandboxRunner
from app.sandbox.factory import create_sandbox_runner
from app.services.analysis_runner import (
    get_owned_session_or_none,
    stream_session_analysis,
)

router = APIRouter(prefix="/sessions", tags=["messages"])


class MessageCreateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    mentor_mode: bool | None = None
    llm_provider: str | None = Field(default=None, max_length=32)
    llm_model: str | None = Field(default=None, max_length=100)


def get_llm() -> BaseChatModel | None:
    return None


def get_sandbox() -> SandboxRunner:
    return create_sandbox_runner()


@router.post("/{session_id}/messages")
async def send_analysis_message(
    session_id: UUID,
    body: MessageCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    storage: Annotated[StorageService, Depends(get_storage)],
    llm: Annotated[BaseChatModel | None, Depends(get_llm)],
    sandbox: Annotated[SandboxRunner, Depends(get_sandbox)],
) -> StreamingResponse:
    session = await get_owned_session_or_none(db, session_id, current_user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sesi analisis tidak ditemukan.",
        )

    ds_res = await db.execute(
        select(Dataset)
        .where(Dataset.session_id == session.id)
        .order_by(Dataset.uploaded_at.desc())
        .limit(1)
    )
    dataset = ds_res.scalar_one_or_none()
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unggah dataset CSV atau Excel terlebih dahulu sebelum mengajukan pertanyaan.",
        )

    active_llm = llm
    if active_llm is None:
        if body.llm_provider and body.llm_model:
            try:
                chosen_provider, chosen_model = validate_requested_model(
                    body.llm_provider, body.llm_model
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
                ) from exc
            active_llm = create_chat_model(provider=chosen_provider, model=chosen_model)
        else:
            active_llm = create_chat_model()

    active_mentor_mode = (
        body.mentor_mode if body.mentor_mode is not None else session.mentor_mode
    )

    event_stream = stream_session_analysis(
        db=db,
        session=session,
        dataset=dataset,
        user_query=body.content.strip(),
        mentor_mode=active_mentor_mode,
        llm=active_llm,
        sandbox=sandbox,
        storage=storage,
    )

    return StreamingResponse(
        event_stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
