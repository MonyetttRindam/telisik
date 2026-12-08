from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Self


@dataclass(slots=True)
class ExecutionResult:
    """Hasil eksekusi satu blok kode Python di sandbox."""

    success: bool
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    charts: list[tuple[str, bytes]] = field(default_factory=list)


class SandboxRunner(ABC):
    """Interface abstrak untuk sandbox eksekusi kode (E2B cloud atau local fallback)."""

    @abstractmethod
    async def start(self, dataset_filename: str, dataset_bytes: bytes) -> None:
        """Inisialisasi lingkungan sandbox dan unggah dataset ke /workspace/."""

    @abstractmethod
    async def run_code(self, code: str, timeout_seconds: int = 30) -> ExecutionResult:
        """Jalankan kode Python di sandbox yang sedang aktif."""

    @abstractmethod
    async def close(self) -> None:
        """Matikan dan bersihkan sandbox agar tidak memakan resource/credit."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()
