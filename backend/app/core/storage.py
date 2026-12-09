import asyncio
import logging
import re
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.security import create_file_access_token

logger = logging.getLogger(__name__)


def extract_clean_filename(raw_filename: str | None, fallback: str = "dataset.csv") -> str:
    """Ambil nama file murni yang aman di Windows maupun Linux (menghapus path traversal & direktori)."""
    if not raw_filename:
        return fallback
    # Normalisasi separator Windows/POSIX agar Path("C:\\a\\b.csv") di Linux tetap mengambil "b.csv"
    normalized = raw_filename.replace("\\", "/")
    name = PurePosixPath(normalized).name
    name = PureWindowsPath(name).name
    name = name.strip().replace("\x00", "")
    return name or fallback


def sanitize_storage_filename(raw_filename: str | None, fallback: str = "dataset.csv") -> str:
    """Sanitasi nama file menjadi ASCII aman untuk object key Supabase Storage & disk lokal."""
    clean_name = extract_clean_filename(raw_filename, fallback=fallback)
    ext = Path(clean_name).suffix.lower()
    stem = clean_name[: -len(ext)] if ext else clean_name
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    if not safe_stem:
        safe_stem = "file"
    safe_ext = re.sub(r"[^a-z0-9.]", "", ext)
    return f"{safe_stem[:100]}{safe_ext}"


class StorageService(ABC):
    """Interface storage agar upload/download file tidak terikat ke disk lokal."""

    @abstractmethod
    async def upload_bytes(
        self,
        object_path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Simpan bytes ke storage dan kembalikan object_path."""

    @abstractmethod
    async def download_bytes(self, object_path: str) -> bytes:
        """Ambil bytes file dari storage."""

    @abstractmethod
    async def delete(self, object_path: str) -> None:
        """Hapus file dari storage."""

    @abstractmethod
    async def get_download_url(self, object_path: str, expires_in: int = 3600) -> str:
        """Hasilkan URL sementara (signed URL) atau path lokal bertoken untuk mengakses file."""

    async def create_signed_upload_url(self, object_path: str) -> str | None:
        """Hasilkan presigned PUT URL untuk direct upload dari browser (opsional)."""
        return None

    async def get_object_size(self, object_path: str) -> int | None:
        """Periksa ukuran file di storage sebelum mengunduh (mengembalikan None jika tidak diketahui)."""
        return None

    async def delete_many(self, object_paths: list[str]) -> None:
        """Hapus banyak file secara best-effort."""
        for path in object_paths:
            try:
                await self.delete(path)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Gagal menghapus file storage '%s': %s", path, exc)

    async def get_download_urls_batch(
        self,
        object_paths: list[str],
        expires_in: int = 3600,
    ) -> dict[str, str | None]:
        """Hasilkan signed URL untuk banyak path secara paralel & toleran error."""
        unique_paths = list(dict.fromkeys(p for p in object_paths if p))
        if not unique_paths:
            return {}

        async def _safe_sign(path: str) -> tuple[str, str | None]:
            try:
                return path, await self.get_download_url(path, expires_in=expires_in)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Gagal membuat download URL untuk '%s': %s", path, exc)
                return path, None

        results = await asyncio.gather(*(_safe_sign(p) for p in unique_paths))
        return dict(results)


class LocalStorageService(StorageService):
    """Storage berbasis folder lokal untuk development/testing."""

    def __init__(self, base_dir: str) -> None:
        self.base_path = Path(base_dir).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _resolve_safe(self, object_path: str) -> Path:
        clean = object_path.lstrip("/").replace("\\", "/")
        target = (self.base_path / clean).resolve()
        if not target.is_relative_to(self.base_path):
            raise ValueError("Invalid storage object path")
        return target

    async def upload_bytes(
        self,
        object_path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        target = self._resolve_safe(object_path)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

        await asyncio.to_thread(_write)
        return object_path

    async def download_bytes(self, object_path: str) -> bytes:
        target = self._resolve_safe(object_path)
        return await asyncio.to_thread(target.read_bytes)

    async def delete(self, object_path: str) -> None:
        target = self._resolve_safe(object_path)

        def _unlink() -> None:
            if target.exists():
                target.unlink()

        await asyncio.to_thread(_unlink)

    async def get_object_size(self, object_path: str) -> int | None:
        target = self._resolve_safe(object_path)

        def _stat() -> int | None:
            return target.stat().st_size if target.is_file() else None

        return await asyncio.to_thread(_stat)

    async def get_download_url(self, object_path: str, expires_in: int = 3600) -> str:
        clean = object_path.lstrip("/").replace("\\", "/")
        token = create_file_access_token(clean, expires_in=expires_in)
        return f"/api/files/{quote(clean)}?token={quote(token)}"


class SupabaseStorageService(StorageService):
    """Client ringan ke Supabase Storage REST API memakai httpx."""

    def __init__(self, supabase_url: str, service_role_key: str, bucket: str) -> None:
        if not supabase_url or not service_role_key:
            raise ValueError("SUPABASE_URL dan SUPABASE_SERVICE_ROLE_KEY wajib diisi")
        self.base_url = supabase_url.rstrip("/")
        self.bucket = bucket
        self.headers = {"apikey": service_role_key}
        # Key baru Supabase (sb_secret_...) bukan JWT sehingga hanya memakai header `apikey`.
        # Key legacy (eyJ...) tetap memerlukan header Authorization Bearer.
        if not service_role_key.startswith("sb_secret_"):
            self.headers["Authorization"] = f"Bearer {service_role_key}"

    def _build_storage_url(self, relative_or_abs: str) -> str:
        if relative_or_abs.startswith(("http://", "https://")):
            return relative_or_abs
        if relative_or_abs.startswith("/"):
            return f"{self.base_url}/storage/v1{relative_or_abs}"
        return f"{self.base_url}/storage/v1/{relative_or_abs}"

    async def upload_bytes(
        self,
        object_path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/{self.bucket}/{quote(clean)}"
        headers = {
            **self.headers,
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, content=data)
            resp.raise_for_status()
        return clean

    async def download_bytes(self, object_path: str) -> bytes:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/authenticated/{self.bucket}/{quote(clean)}"
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(url, headers=self.headers)
            resp.raise_for_status()
            return resp.content

    async def get_object_size(self, object_path: str) -> int | None:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/authenticated/{self.bucket}/{quote(clean)}"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.head(url, headers=self.headers)
                if resp.status_code == 404:
                    raise FileNotFoundError(f"Object '{clean}' tidak ditemukan di Supabase Storage.")
                resp.raise_for_status()
                content_length = resp.headers.get("content-length")
                return int(content_length) if content_length and content_length.isdigit() else None
        except FileNotFoundError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("Gagal mengecek ukuran object '%s': %s", clean, exc)
            return None

    async def delete(self, object_path: str) -> None:
        await self.delete_many([object_path])

    async def delete_many(self, object_paths: list[str]) -> None:
        clean_paths = [p.lstrip("/") for p in object_paths if p]
        if not clean_paths:
            return
        url = f"{self.base_url}/storage/v1/object/{self.bucket}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            for start in range(0, len(clean_paths), 100):
                chunk = clean_paths[start : start + 100]
                try:
                    resp = await client.request(
                        "DELETE",
                        url,
                        headers=self.headers,
                        json={"prefixes": chunk},
                    )
                    resp.raise_for_status()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Gagal menghapus batch file storage (%d file): %s", len(chunk), exc)

    async def get_download_url(self, object_path: str, expires_in: int = 3600) -> str:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/sign/{self.bucket}/{quote(clean)}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url,
                headers=self.headers,
                json={"expiresIn": expires_in},
            )
            resp.raise_for_status()
            signed_path = resp.json()["signedURL"]
        return self._build_storage_url(signed_path)

    async def get_download_urls_batch(
        self,
        object_paths: list[str],
        expires_in: int = 3600,
    ) -> dict[str, str | None]:
        """Gunakan bulk sign Supabase (/object/sign/{bucket}) agar hemat HTTP roundtrip."""
        unique_paths = list(dict.fromkeys(p.lstrip("/") for p in object_paths if p))
        if not unique_paths:
            return {}

        url = f"{self.base_url}/storage/v1/object/sign/{self.bucket}"
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    url,
                    headers=self.headers,
                    json={"expiresIn": expires_in, "paths": unique_paths},
                )
                resp.raise_for_status()
                items = resp.json()
                if isinstance(items, list):
                    mapped: dict[str, str | None] = {p: None for p in unique_paths}
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        path = str(item.get("path") or "").lstrip("/")
                        signed_url = item.get("signedURL")
                        if path and isinstance(signed_url, str) and signed_url:
                            mapped[path] = self._build_storage_url(signed_url)
                    return mapped
        except Exception as exc:  # noqa: BLE001
            logger.warning("Bulk sign Supabase gagal, fallback ke sign paralel: %s", exc)

        return await super().get_download_urls_batch(unique_paths, expires_in=expires_in)

    async def create_signed_upload_url(self, object_path: str) -> str | None:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/upload/sign/{self.bucket}/{quote(clean)}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=self.headers)
            resp.raise_for_status()
            rel_url = resp.json()["url"]
        return self._build_storage_url(rel_url)


def get_storage_service() -> StorageService:
    settings = get_settings()
    if settings.storage_provider == "supabase":
        return SupabaseStorageService(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            bucket=settings.supabase_storage_bucket,
        )
    return LocalStorageService(base_dir=settings.local_storage_dir)
