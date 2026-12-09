from pathlib import Path
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import bearer_scheme
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decode_access_token, verify_file_access_token
from app.models.session import AnalysisSession

router = APIRouter(tags=["files"])


async def _is_authorized_via_bearer(
    credentials: HTTPAuthorizationCredentials | None,
    normalized_path: str,
    db: AsyncSession,
) -> bool:
    if credentials is None or not credentials.credentials:
        return False
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = UUID(str(payload.get("sub")))
    except (jwt.PyJWTError, ValueError):
        return False

    # Format path lokal: sessions/{session_id}/...
    parts = normalized_path.split("/")
    if len(parts) < 2 or parts[0] != "sessions":
        return False
    try:
        session_id = UUID(parts[1])
    except ValueError:
        return False

    res = await db.execute(
        select(AnalysisSession.id).where(
            AnalysisSession.id == session_id,
            AnalysisSession.user_id == user_id,
        )
    )
    return res.scalar_one_or_none() is not None


@router.get("/files/{file_path:path}")
async def serve_local_storage_file(
    file_path: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    token: Annotated[str | None, Query()] = None,
) -> FileResponse:
    """Melayani file chart/export lokal secara aman (signed token atau Bearer owner) saat mode lokal."""
    settings = get_settings()
    if settings.storage_provider != "local":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint file lokal tidak aktif pada mode Supabase Storage.",
        )

    normalized_path = file_path.lstrip("/").replace("\\", "/")
    authorized = bool(token and verify_file_access_token(token, normalized_path)) or (
        await _is_authorized_via_bearer(credentials, normalized_path, db)
    )

    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akses file membutuhkan token yang valid.",
        )

    base_dir = Path(settings.local_storage_dir).resolve()
    target = (base_dir / normalized_path).resolve()
    if not target.is_relative_to(base_dir) or not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File tidak ditemukan.",
        )
    return FileResponse(path=target)
