from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Self

DEFAULT_MAX_OUTPUT_CHARS = 20_000


@dataclass(slots=True)
class ExecutionResult:
    """Hasil eksekusi satu blok kode Python di sandbox."""

    success: bool
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    charts: list[tuple[str, bytes]] = field(default_factory=list)


def build_loader_helper_code() -> str:
    """Kode fungsi `load_telisik_df()` bersama untuk Sandbox maupun Jupyter Notebook export."""
    return (
        "def load_telisik_df(path=DATA_PATH):\n"
        "    import csv\n"
        "    from pathlib import Path\n"
        "    import pandas as pd\n"
        "    ext = Path(path).suffix.lower()\n"
        "    if ext == '.csv':\n"
        "        last_err = None\n"
        "        for enc in ('utf-8-sig', 'utf-8', 'latin-1'):\n"
        "            try:\n"
        "                with open(path, 'r', encoding=enc) as _fh:\n"
        "                    sample = _fh.read(8192)\n"
        "            except UnicodeDecodeError as _ue:\n"
        "                last_err = _ue\n"
        "                continue\n"
        "            first_line = next((ln for ln in sample.splitlines() if ln.strip()), '')\n"
        "            candidate_seps = []\n"
        "            if first_line:\n"
        "                counts = [(sep, first_line.count(sep)) for sep in (',', ';', '\\t', '|')]\n"
        "                counts.sort(key=lambda item: item[1], reverse=True)\n"
        "                if counts[0][1] > 0:\n"
        "                    candidate_seps.append(counts[0][0])\n"
        "            try:\n"
        "                sniffed = csv.Sniffer().sniff(sample, delimiters=',;\\t|').delimiter\n"
        "                if sniffed not in candidate_seps:\n"
        "                    candidate_seps.append(sniffed)\n"
        "            except Exception:\n"
        "                pass\n"
        "            for _sep in (',', ';', '\\t', '|'):\n"
        "                if _sep not in candidate_seps:\n"
        "                    candidate_seps.append(_sep)\n"
        "            single_col_fallback = None\n"
        "            for _sep in candidate_seps:\n"
        "                try:\n"
        "                    _df = pd.read_csv(path, encoding=enc, sep=_sep)\n"
        "                    if _df.shape[1] > 1:\n"
        "                        return _df\n"
        "                    if single_col_fallback is None:\n"
        "                        single_col_fallback = _df\n"
        "                except Exception as _pe:\n"
        "                    last_err = _pe\n"
        "                    continue\n"
        "            try:\n"
        "                _df = pd.read_csv(path, encoding=enc, sep=None, engine='python')\n"
        "                if _df.shape[1] > 1:\n"
        "                    return _df\n"
        "                if single_col_fallback is None:\n"
        "                    single_col_fallback = _df\n"
        "            except Exception as _fe:\n"
        "                last_err = _fe\n"
        "            for _sep in candidate_seps:\n"
        "                try:\n"
        "                    _df = pd.read_csv(path, encoding=enc, sep=_sep, on_bad_lines='skip')\n"
        "                    if _df.shape[1] > 1:\n"
        "                        return _df\n"
        "                except Exception as _be:\n"
        "                    last_err = _be\n"
        "                    continue\n"
        "            try:\n"
        "                _df = pd.read_csv(\n"
        "                    path, encoding=enc, sep=None, engine='python', on_bad_lines='skip'\n"
        "                )\n"
        "                if _df.shape[1] > 1:\n"
        "                    return _df\n"
        "            except Exception as _be2:\n"
        "                last_err = _be2\n"
        "            if single_col_fallback is not None:\n"
        "                return single_col_fallback\n"
        "        raise ValueError(f'Gagal membaca file CSV: {last_err}')\n"
        "    elif ext == '.xlsx':\n"
        "        return pd.read_excel(path, engine='openpyxl')\n"
        "    raise ValueError(f'Format file tidak didukung: {ext}. Gunakan .csv atau .xlsx.')\n"
    )


def build_sandbox_preamble(data_path: str, workdir: str | None = None) -> str:
    """Preamble Python standar untuk E2B maupun local sandbox.

    Menjamin `DATA_PATH`, `os.environ['TELISIK_DATA_PATH']`, helper `load_telisik_df`,
    serta `df` selalu siap pakai (tahan terhadap CSV titik-koma, tab, & encoding Latin-1).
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
        f"{build_loader_helper_code()}"
        "_TELISIK_LOAD_ERROR = None\n"
        "try:\n"
        "    df = load_telisik_df(DATA_PATH)\n"
        "except Exception as _load_exc:\n"
        "    df = None\n"
        "    _TELISIK_LOAD_ERROR = str(_load_exc)\n"
    )


class SandboxRunner(ABC):
    """Interface abstrak untuk sandbox eksekusi kode (E2B cloud atau local fallback)."""

    @abstractmethod
    async def start(self, dataset_filename: str, dataset_bytes: bytes) -> None:
        """Inisialisasi lingkungan sandbox dan unggah dataset ke /workspace/."""

    @abstractmethod
    async def run_code(
        self,
        code: str,
        timeout_seconds: int = 30,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    ) -> ExecutionResult:
        """Jalankan kode Python di sandbox yang sedang aktif."""

    @abstractmethod
    async def close(self) -> None:
        """Matikan dan bersihkan sandbox agar tidak memakan resource/credit."""

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()
