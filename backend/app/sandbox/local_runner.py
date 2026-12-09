import asyncio
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app.core.storage import sanitize_storage_filename
from app.sandbox.base import (
    DEFAULT_MAX_OUTPUT_CHARS,
    ExecutionResult,
    SandboxRunner,
    build_sandbox_preamble,
)

MAX_OUTPUT_CHARS = DEFAULT_MAX_OUTPUT_CHARS
SAFE_ENV_KEYS = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE")


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n... [output dipotong {omitted} karakter]"


class LocalSubprocessRunner(SandboxRunner):
    """Fallback sandbox berbasis child subprocess Python di folder sementara.

    Cocok untuk development & unit test lokal tanpa API key E2B.
    Env var sensitif (.env backend) tidak diteruskan ke subprocess.
    """

    def __init__(self) -> None:
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._workdir: Path | None = None
        self._dataset_path: Path | None = None
        self._step_counter = 0

    async def start(self, dataset_filename: str, dataset_bytes: bytes) -> None:
        await self.close()
        self._temp_dir = tempfile.TemporaryDirectory(prefix="telisik_sandbox_")
        self._workdir = Path(self._temp_dir.name)
        safe_name = sanitize_storage_filename(dataset_filename, fallback="dataset.csv")
        self._dataset_path = self._workdir / safe_name
        self._dataset_path.write_bytes(dataset_bytes)
        self._step_counter = 0

    def _build_safe_env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        for key in SAFE_ENV_KEYS:
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
        env["MPLBACKEND"] = "Agg"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        if self._dataset_path is not None:
            env["TELISIK_DATA_PATH"] = str(self._dataset_path)
        return env

    async def run_code(
        self,
        code: str,
        timeout_seconds: int = 30,
        max_output_chars: int = MAX_OUTPUT_CHARS,
    ) -> ExecutionResult:
        if self._workdir is None or self._dataset_path is None:
            raise RuntimeError("Sandbox belum diinisialisasi. Panggil start() terlebih dahulu.")

        self._step_counter += 1
        before_pngs = {
            p.name: p.stat().st_mtime_ns for p in self._workdir.glob("*.png") if p.is_file()
        }

        preamble = build_sandbox_preamble(data_path=str(self._dataset_path))
        script_path = self._workdir / f"_telisik_step_{self._step_counter}.py"
        script_path.write_text(f"{preamble}\n{code}\n", encoding="utf-8")

        start_ts = time.perf_counter()

        def _execute_sync() -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(self._workdir),
                env=self._build_safe_env(),
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )

        try:
            completed = await asyncio.to_thread(_execute_sync)
        except subprocess.TimeoutExpired:
            elapsed_ms = int((time.perf_counter() - start_ts) * 1000)
            return ExecutionResult(
                success=False,
                stdout="",
                stderr=f"TimeoutError: Eksekusi kode melebihi batas {timeout_seconds} detik.",
                duration_ms=elapsed_ms,
                charts=[],
            )

        elapsed_ms = int((time.perf_counter() - start_ts) * 1000)
        stdout = _truncate(
            completed.stdout.decode("utf-8", errors="replace").strip(),
            limit=max_output_chars,
        )
        stderr = _truncate(
            completed.stderr.decode("utf-8", errors="replace").strip(),
            limit=max_output_chars,
        )

        charts: list[tuple[str, bytes]] = []
        if completed.returncode == 0:
            for png in sorted(self._workdir.glob("*.png")):
                if not png.is_file():
                    continue
                prev_mtime = before_pngs.get(png.name)
                if prev_mtime is None or png.stat().st_mtime_ns != prev_mtime:
                    charts.append((png.name, png.read_bytes()))
        else:
            # Bersihkan PNG parsial dari attempt yang gagal agar tidak terbawa ke retry berikutnya
            for png in self._workdir.glob("*.png"):
                if png.is_file() and png.name not in before_pngs:
                    png.unlink(missing_ok=True)

        return ExecutionResult(
            success=completed.returncode == 0,
            stdout=stdout,
            stderr=stderr,
            duration_ms=elapsed_ms,
            charts=charts,
        )

    async def close(self) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None
        self._workdir = None
        self._dataset_path = None
