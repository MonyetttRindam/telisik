import base64
import logging
import time

from app.core.storage import sanitize_storage_filename
from app.sandbox.base import (
    DEFAULT_MAX_OUTPUT_CHARS,
    ExecutionResult,
    SandboxRunner,
    build_sandbox_preamble,
)
from app.sandbox.local_runner import _truncate

logger = logging.getLogger(__name__)


class E2BSandboxRunner(SandboxRunner):
    """Cloud sandbox terisolasi berbasis E2B Code Interpreter (MicroVM Linux)."""

    def __init__(self, api_key: str, sandbox_lifetime_seconds: int = 300) -> None:
        if not api_key.strip():
            raise ValueError(
                "E2B_API_KEY belum diisi di .env. Daftar gratis ($100 credit) di https://e2b.dev/"
            )
        self._api_key = api_key
        self._sandbox_lifetime = sandbox_lifetime_seconds
        self._sandbox = None
        self._remote_data_path: str | None = None
        self._seen_pngs: set[str] = set()

    async def start(self, dataset_filename: str, dataset_bytes: bytes) -> None:
        await self.close()
        from e2b_code_interpreter import AsyncSandbox

        safe_name = sanitize_storage_filename(dataset_filename, fallback="dataset.csv")
        self._remote_data_path = f"/workspace/{safe_name}"
        self._seen_pngs = set()

        self._sandbox = await AsyncSandbox.create(
            api_key=self._api_key,
            timeout=self._sandbox_lifetime,
            allow_internet_access=False,
            envs={
                "TELISIK_DATA_PATH": self._remote_data_path,
                "MPLBACKEND": "Agg",
                "PYTHONIOENCODING": "utf-8",
            },
        )
        try:
            await self._sandbox.files.make_dir("/workspace")
            await self._sandbox.files.write(self._remote_data_path, dataset_bytes)
        except Exception:
            await self.close()
            raise

    async def run_code(
        self,
        code: str,
        timeout_seconds: int = 30,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    ) -> ExecutionResult:
        if self._sandbox is None or self._remote_data_path is None:
            raise RuntimeError("E2B Sandbox belum diinisialisasi. Panggil start() terlebih dahulu.")

        preamble = build_sandbox_preamble(data_path=self._remote_data_path, workdir="/workspace")
        wrapped_code = f"{preamble}\n{code}\n"

        start_ts = time.perf_counter()
        try:
            execution = await self._sandbox.run_code(
                wrapped_code,
                envs={
                    "TELISIK_DATA_PATH": self._remote_data_path,
                    "MPLBACKEND": "Agg",
                    "PYTHONIOENCODING": "utf-8",
                },
                timeout=float(timeout_seconds),
                request_timeout=float(timeout_seconds) + 15.0,
            )
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = int((time.perf_counter() - start_ts) * 1000)
            return ExecutionResult(
                success=False,
                stdout="",
                stderr=_truncate(f"{type(exc).__name__}: {exc}", limit=max_output_chars),
                duration_ms=elapsed_ms,
                charts=[],
            )

        elapsed_ms = int((time.perf_counter() - start_ts) * 1000)

        stdout = _truncate(
            "\n".join(line.rstrip("\r\n") for line in execution.logs.stdout).strip(),
            limit=max_output_chars,
        )
        stderr_parts = [line.rstrip("\r\n") for line in execution.logs.stderr]
        if execution.error is not None:
            stderr_parts.append(
                f"{execution.error.name}: {execution.error.value}\n{execution.error.traceback}"
            )
        stderr = _truncate("\n".join(stderr_parts).strip(), limit=max_output_chars)
        success = execution.error is None

        charts: list[tuple[str, bytes]] = []
        if success:
            try:
                entries = await self._sandbox.files.list("/workspace")
                for entry in sorted(entries, key=lambda e: e.name):
                    if entry.name.lower().endswith(".png") and entry.name not in self._seen_pngs:
                        raw = await self._sandbox.files.read(entry.path, format="bytes")
                        charts.append((entry.name, bytes(raw)))
                        self._seen_pngs.add(entry.name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Gagal membaca file PNG dari E2B workspace: %s", exc)

            # Fallback jika grafik hanya muncul sebagai inline PNG hasil IPython
            if not charts:
                for idx, res in enumerate(execution.results, start=1):
                    if res.png:
                        charts.append((f"chart_inline_{idx}.png", base64.b64decode(res.png)))
        else:
            # Bersihkan PNG parsial yang dibuat attempt gagal agar tidak terbawa ke retry berikutnya
            try:
                entries = await self._sandbox.files.list("/workspace")
                for entry in entries:
                    if entry.name.lower().endswith(".png") and entry.name not in self._seen_pngs:
                        await self._sandbox.files.remove(entry.path)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Gagal membersihkan PNG parsial E2B: %s", exc)

        return ExecutionResult(
            success=success,
            stdout=stdout,
            stderr=stderr,
            duration_ms=elapsed_ms,
            charts=charts,
        )

    async def close(self) -> None:
        if self._sandbox is not None:
            try:
                await self._sandbox.kill()
            finally:
                self._sandbox = None
                self._remote_data_path = None
                self._seen_pngs = set()
