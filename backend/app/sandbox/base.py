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


def build_sandbox_preamble(data_path: str, workdir: str | None = None) -> str:
    """Preamble Python standar untuk E2B maupun local sandbox.

    Menjamin `DATA_PATH`, `os.environ['TELISIK_DATA_PATH']`, helper `load_telisik_df`,
    serta `df` selalu siap pakai (tahan terhadap CSV titik-koma & encoding Latin-1).
    """
    chdir_line = f"os.chdir({workdir!r})\n" if workdir else ""
    return (
        "import os\n"
        "from pathlib import Path\n"
        f"{chdir_line}"
        f"DATA_PATH = {data_path!r}\n"
        "os.environ['TELISIK_DATA_PATH'] = DATA_PATH\n"
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "plt.show = lambda *args, **kwargs: None\n"
        "def load_telisik_df(path=DATA_PATH):\n"
        "    import pandas as pd\n"
        "    ext = Path(path).suffix.lower()\n"
        "    if ext == '.csv':\n"
        "        for enc in ('utf-8-sig', 'utf-8', 'latin-1'):\n"
        "            try:\n"
        "                _df = pd.read_csv(path, encoding=enc)\n"
        "                if _df.shape[1] == 1:\n"
        "                    first_line = Path(path).read_text(encoding=enc, errors='ignore').splitlines()[:1]\n"
        "                    if first_line and ';' in first_line[0]:\n"
        "                        _df = pd.read_csv(path, encoding=enc, sep=';')\n"
        "                return _df\n"
        "            except UnicodeDecodeError:\n"
        "                continue\n"
        "        return pd.read_csv(path, encoding='latin-1')\n"
        "    elif ext in ('.xlsx', '.xls'):\n"
        "        return pd.read_excel(path)\n"
        "    raise ValueError(f'Format file tidak didukung: {ext}')\n"
        "try:\n"
        "    df = load_telisik_df(DATA_PATH)\n"
        "except Exception:\n"
        "    df = None\n"
    )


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
