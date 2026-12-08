from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import quote

import httpx

from app.core.config import get_settings


class StorageService(ABC):
    """Interface storage agar upload/download file tidak terikat ke disk lokal Railway."""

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
        """Hasilkan URL sementara (signed URL) atau path lokal untuk mengakses file."""

    async def create_signed_upload_url(self, object_path: str) -> str | None:
        """Hasilkan presigned PUT URL untuk direct upload dari browser (opsional)."""
        return None


class LocalStorageService(StorageService):
    """Storage berbasis folder lokal untuk development sebelum Supabase aktif."""

    def __init__(self, base_dir: str) -> None:
        self.base_path = Path(base_dir).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _resolve_safe(self, object_path: str) -> Path:
        clean = object_path.lstrip("/").replace("\\", "/")
        target = (self.base_path / clean).resolve()
        if not str(target).startswith(str(self.base_path)):
            raise ValueError("Invalid storage object path")
        return target

    async def upload_bytes(
        self,
        object_path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        target = self._resolve_safe(object_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return object_path

    async def download_bytes(self, object_path: str) -> bytes:
        target = self._resolve_safe(object_path)
        return target.read_bytes()

    async def delete(self, object_path: str) -> None:
        target = self._resolve_safe(object_path)
        if target.exists():
            target.unlink()

    async def get_download_url(self, object_path: str, expires_in: int = 3600) -> str:
        return f"/api/files/{quote(object_path.lstrip('/'))}"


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

    async def delete(self, object_path: str) -> None:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/{self.bucket}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                "DELETE",
                url,
                headers=self.headers,
                json={"prefixes": [clean]},
            )
            resp.raise_for_status()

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
        return f"{self.base_url}/storage/v1{signed_path}"

    async def create_signed_upload_url(self, object_path: str) -> str | None:
        clean = object_path.lstrip("/")
        url = f"{self.base_url}/storage/v1/object/upload/sign/{self.bucket}/{quote(clean)}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=self.headers)
            resp.raise_for_status()
            rel_url = resp.json()["url"]
        if rel_url.startswith("/"):
            return f"{self.base_url}/storage/v1{rel_url}"
        return f"{self.base_url}/storage/v1/{rel_url}"


def get_storage_service() -> StorageService:
    settings = get_settings()
    if settings.storage_provider == "supabase":
        return SupabaseStorageService(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
            bucket=settings.supabase_storage_bucket,
        )
    return LocalStorageService(base_dir=settings.local_storage_dir)
