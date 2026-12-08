from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.core.config import get_settings

router = APIRouter(tags=["files"])


@router.get("/files/{file_path:path}")
async def serve_local_storage_file(file_path: str) -> FileResponse:
    """Melayani file chart/export lokal saat STORAGE_PROVIDER=local (development)."""
    settings = get_settings()
    if settings.storage_provider != "local":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint file lokal tidak aktif pada mode Supabase Storage.",
        )

    base_dir = Path(settings.local_storage_dir).resolve()
    target = (base_dir / file_path.lstrip("/")).resolve()
    if not str(target).startswith(str(base_dir)) or not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File tidak ditemukan.",
        )
    return FileResponse(path=target)
