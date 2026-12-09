import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import build_analysis_graph
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.storage import StorageService, sanitize_storage_filename
from app.models.agent_step import AgentStep
from app.models.dataset import Dataset
from app.models.enums import AgentName, MessageRole, StepStatus
from app.models.message import Message
from app.models.session import AnalysisSession
from app.sandbox.base import SandboxRunner

logger = logging.getLogger(__name__)
_STREAM_END = object()
_SSE_HEARTBEAT_SECONDS = 12.0
_ACTIVE_SESSION_RUNS: set[UUID] = set()


def is_session_running(session_id: UUID) -> bool:
    return session_id in _ACTIVE_SESSION_RUNS


def format_sse_event(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


async def stream_session_analysis(
    *,
    db: AsyncSession,
    session: AnalysisSession,
    dataset: Dataset,
    user_query: str,
    mentor_mode: bool,
    llm: BaseChatModel,
    sandbox: SandboxRunner,
    storage: StorageService,
) -> AsyncGenerator[str, None]:
    """Menjalankan multi-agent LangGraph + persist ke DB sambil mengalirkan event SSE."""
    settings = get_settings()
    _ACTIVE_SESSION_RUNS.add(session.id)

    try:
        # 1. Ambil riwayat chat terakhir sebelum menambahkan pesan baru
        history_res = await db.execute(
            select(Message)
            .where(Message.session_id == session.id)
            .order_by(Message.created_at.desc())
            .limit(10)
        )
        prior_messages = list(reversed(history_res.scalars().all()))
        chat_history = [
            {"role": msg.role.value, "content": msg.content}
            for msg in prior_messages
            if msg.content.strip()
        ]

        # 2. Simpan pesan user & buat placeholder pesan assistant (sesuai Blueprint Bagian 3)
        user_msg = Message(
            session_id=session.id,
            role=MessageRole.USER,
            content=user_query,
        )
        assistant_msg = Message(
            session_id=session.id,
            role=MessageRole.ASSISTANT,
            content="",
        )
        db.add_all([user_msg, assistant_msg])
        if session.mentor_mode != mentor_mode:
            session.mentor_mode = mentor_mode
        session.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(assistant_msg)

        yield format_sse_event("session_ack", {"message_id": str(assistant_msg.id)})

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | object] = asyncio.Queue()
        persisted_steps_count = 0

        async def on_event(event_name: str, data: dict[str, Any]) -> None:
            await queue.put((event_name, data))

        async def on_persist_step(step_payload: dict[str, Any]) -> str:
            nonlocal persisted_steps_count
            step = AgentStep(
                message_id=assistant_msg.id,
                step_order=int(step_payload["step_order"]),
                agent=AgentName(step_payload["agent"]),
                code=step_payload.get("code"),
                output_text=step_payload.get("output_text"),
                chart_path=step_payload.get("chart_path"),
                status=StepStatus(step_payload["status"]),
                attempt=int(step_payload.get("attempt", 1)),
                duration_ms=int(step_payload.get("duration_ms", 0)),
            )
            db.add(step)
            await db.commit()
            await db.refresh(step)
            persisted_steps_count += 1
            return str(step.id)

        async def on_upload_chart(
            step_order: int, filename: str, chart_bytes: bytes
        ) -> tuple[str, str]:
            safe_chart = sanitize_storage_filename(filename, fallback=f"chart_step_{step_order}.png")
            object_path = (
                f"sessions/{session.id}/charts/{assistant_msg.id}_step_{step_order}_{safe_chart}"
            )
            stored = await storage.upload_bytes(object_path, chart_bytes, content_type="image/png")
            download_url = await storage.get_download_url(stored)
            return stored, download_url

        async def _safe_update_assistant_content(content_text: str) -> None:
            try:
                await db.rollback()
                msg_res = await db.execute(
                    select(Message).where(Message.id == assistant_msg.id)
                )
                fresh_msg = msg_res.scalar_one_or_none()
                if fresh_msg is not None:
                    fresh_msg.content = content_text
                    await db.commit()
            except Exception as persist_exc:  # noqa: BLE001
                logger.warning("Gagal memperbarui pesan assistant setelah error/cancel: %s", persist_exc)
                try:
                    await db.rollback()
                except Exception as rollback_exc:  # noqa: BLE001
                    logger.debug("Rollback pasca-error gagal: %s", rollback_exc)

        async def run_pipeline() -> None:
            sandbox_started = False

            async def ensure_sandbox_ready() -> None:
                nonlocal sandbox_started
                if not sandbox_started:
                    dataset_bytes = await storage.download_bytes(dataset.storage_path)
                    await sandbox.start(
                        dataset_filename=dataset.filename, dataset_bytes=dataset_bytes
                    )
                    sandbox_started = True

            try:
                compiled_graph = build_analysis_graph(
                    llm=llm,
                    sandbox=sandbox,
                    max_code_retries=settings.max_code_retries,
                    timeout_seconds=settings.sandbox_timeout_seconds,
                    llm_timeout_seconds=settings.llm_timeout_seconds,
                    on_event=on_event,
                    on_persist_step=on_persist_step,
                    on_upload_chart=on_upload_chart,
                    ensure_sandbox_ready=ensure_sandbox_ready,
                )

                initial_state: AgentState = {
                    "session_id": str(session.id),
                    "assistant_message_id": str(assistant_msg.id),
                    "user_query": user_query,
                    "mentor_mode": mentor_mode,
                    "dataset_filename": dataset.filename,
                    "profile_json": dataset.profile_json or {},
                    "chat_history": chat_history,
                    "verification_retries": 0,
                    "needs_reviewer_revision": False,
                }

                final_state = await compiled_graph.ainvoke(initial_state)

                assistant_msg.content = str(final_state.get("final_insight", "")).strip()
                session.updated_at = datetime.now(UTC)
                await db.commit()

                await queue.put(("done", {"message_id": str(assistant_msg.id)}))
            except asyncio.CancelledError:
                # Client disconnect atau tombol Hentikan ditekan: hindari placeholder content=""
                if persisted_steps_count > 0:
                    await _safe_update_assistant_content("Proses analisis dihentikan oleh pengguna.")
                else:
                    try:
                        await db.rollback()
                        msg_res = await db.execute(
                            select(Message).where(Message.id == assistant_msg.id)
                        )
                        fresh_msg = msg_res.scalar_one_or_none()
                        if fresh_msg is not None and not fresh_msg.content.strip():
                            await db.delete(fresh_msg)
                            await db.commit()
                    except Exception as cancel_exc:  # noqa: BLE001
                        logger.debug("Gagal membersihkan placeholder cancel: %s", cancel_exc)
                raise
            except Exception as exc:
                logger.exception("Pipeline analisis gagal pada sesi %s", session.id)
                err_msg = str(exc).strip() or "Terjadi kesalahan saat menjalankan analisis."
                await _safe_update_assistant_content(f"Analisis gagal diselesaikan: {err_msg}")
                await queue.put(("error", {"code": "ANALYSIS_FAILED", "message": err_msg}))
                await queue.put(("done", {"message_id": str(assistant_msg.id)}))
            finally:
                # Selalu tutup sandbox (idempoten) agar E2B MicroVM tidak pernah bocor meski start() gagal parsial
                try:
                    await sandbox.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.warning("Gagal menutup sandbox: %s", close_exc)
                await queue.put(_STREAM_END)

        worker_task = asyncio.create_task(run_pipeline())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=_SSE_HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item is _STREAM_END:
                    break
                event_name, event_data = item  # type: ignore[misc]
                yield format_sse_event(event_name, event_data)
        finally:
            if not worker_task.done():
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
    finally:
        _ACTIVE_SESSION_RUNS.discard(session.id)


async def get_owned_session_or_none(
    db: AsyncSession, session_id: UUID, user_id: UUID
) -> AnalysisSession | None:
    result = await db.execute(
        select(AnalysisSession).where(
            AnalysisSession.id == session_id,
            AnalysisSession.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()
