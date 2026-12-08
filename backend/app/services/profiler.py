import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.sandbox.base import SandboxRunner

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
PROFILE_START_MARKER = "__TELISIK_PROFILE_START__"
PROFILE_END_MARKER = "__TELISIK_PROFILE_END__"

PROFILER_SCRIPT = rf"""
import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd

ID_LIKE_COL_RE = re.compile(
    r"(?:^|[_\s\-.])(id|no|nomor|wa|whatsapp|hp|telp|telepon|phone|nim|nik|ktp|kode|code|trx|invoice)(?:$|[_\s\-.])",
    re.IGNORECASE,
)

def is_identifier_column(col_name: str, series: pd.Series, total_rows: int) -> bool:
    if ID_LIKE_COL_RE.search(str(col_name)):
        return True
    if total_rows >= 20 and pd.api.types.is_integer_dtype(series):
        non_null = series.dropna()
        if len(non_null) > 0 and (non_null.nunique() / len(non_null)) > 0.95 and float(non_null.min()) >= 10000:
            return True
    return False

DATA_PATH = os.environ["TELISIK_DATA_PATH"]
ext = Path(DATA_PATH).suffix.lower()

def load_dataframe(path: str, extension: str) -> pd.DataFrame:
    if extension == ".csv":
        for encoding in ("utf-8-sig", "utf-8", "latin-1"):
            try:
                df = pd.read_csv(path, encoding=encoding)
                if df.shape[1] == 1:
                    first_line = Path(path).read_text(encoding=encoding, errors="ignore").splitlines()[:1]
                    if first_line and ";" in first_line[0]:
                        df = pd.read_csv(path, encoding=encoding, sep=";")
                return df
            except UnicodeDecodeError:
                continue
        raise ValueError("Gagal membaca file CSV dengan encoding standar.")
    elif extension in (".xlsx", ".xls"):
        return pd.read_excel(path)
    else:
        raise ValueError(f"Format file tidak didukung: {{extension}}")

def clean_val(v):
    if v is None:
        return None
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer, int)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, 4)
    if pd.isna(v):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)

df = load_dataframe(DATA_PATH, ext)
row_count = int(len(df))
column_count = int(len(df.columns))
duplicate_rows_count = int(df.duplicated().sum()) if row_count > 0 else 0

columns_profile = []
outlier_row_mask = pd.Series(False, index=df.index)
missing_columns_count = 0

for col in df.columns:
    series = df[col]
    missing_count = int(series.isna().sum())
    if missing_count > 0:
        missing_columns_count += 1
    missing_pct = round((missing_count / row_count) * 100, 2) if row_count > 0 else 0.0
    unique_count = int(series.nunique(dropna=True))

    stats = {{}}
    outlier_count = 0
    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        non_null = series.dropna()
        if len(non_null) > 0:
            if not is_identifier_column(str(col), series, row_count):
                q1 = float(non_null.quantile(0.25))
                q3 = float(non_null.quantile(0.75))
                iqr = q3 - q1
                if iqr > 0:
                    col_outliers = (series < (q1 - 1.5 * iqr)) | (series > (q3 + 1.5 * iqr))
                    outlier_count = int(col_outliers.sum())
                    outlier_row_mask = outlier_row_mask | col_outliers.fillna(False)
            stats = {{
                "min": clean_val(non_null.min()),
                "max": clean_val(non_null.max()),
                "mean": clean_val(non_null.mean()),
                "median": clean_val(non_null.median()),
                "std": clean_val(non_null.std()) if len(non_null) > 1 else 0.0,
            }}
    else:
        top_counts = series.dropna().astype(str).value_counts().head(5)
        stats = {{"top_values": {{str(k): int(v) for k, v in top_counts.items()}}}}

    columns_profile.append({{
        "name": str(col),
        "dtype": str(series.dtype),
        "missing_count": missing_count,
        "missing_pct": missing_pct,
        "unique_count": unique_count,
        "stats": stats,
        "outlier_count": outlier_count,
    }})

strong_correlations = []
numeric_df = df.select_dtypes(include=[np.number])
if numeric_df.shape[1] >= 2 and row_count >= 3:
    corr_matrix = numeric_df.corr(numeric_only=True)
    cols = list(corr_matrix.columns)
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            r_val = corr_matrix.iloc[i, j]
            if pd.notna(r_val) and abs(float(r_val)) >= 0.7:
                strong_correlations.append({{
                    "col_a": str(cols[i]),
                    "col_b": str(cols[j]),
                    "r": round(float(r_val), 4),
                }})
    strong_correlations.sort(key=lambda item: abs(item["r"]), reverse=True)
    strong_correlations = strong_correlations[:20]

sample_rows = [
    {{str(k): clean_val(v) for k, v in row.items()}}
    for row in df.head(5).to_dict(orient="records")
]

result = {{
    "row_count": row_count,
    "column_count": column_count,
    "profile": {{
        "summary": {{
            "missing_columns_count": missing_columns_count,
            "outlier_rows_count": int(outlier_row_mask.sum()),
            "duplicate_rows_count": duplicate_rows_count,
            "strong_correlations_count": len(strong_correlations),
        }},
        "columns": columns_profile,
        "strong_correlations": strong_correlations,
        "sample_rows": sample_rows,
    }},
}}

print("{PROFILE_START_MARKER}")
print(json.dumps(result, ensure_ascii=False))
print("{PROFILE_END_MARKER}")
"""


@dataclass(slots=True)
class ProfileResult:
    row_count: int
    column_count: int
    profile_json: dict[str, Any]


def validate_dataset_upload(filename: str, file_size: int) -> None:
    """Validasi ekstensi (CSV/Excel) dan batas ukuran unggah sesuai Dokumen Desain (20 MB)."""
    settings = get_settings()
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Format file '{ext or 'tanpa ekstensi'}' tidak didukung. Gunakan file CSV atau Excel (.csv, .xlsx, .xls)."
        )
    if file_size <= 0:
        raise ValueError("File dataset kosong.")
    if file_size > settings.max_upload_bytes:
        raise ValueError(
            f"Ukuran file melebihi batas maksimal {settings.max_upload_mb} MB."
        )


def _extract_profile_payload(stdout: str) -> dict[str, Any]:
    start_idx = stdout.find(PROFILE_START_MARKER)
    end_idx = stdout.find(PROFILE_END_MARKER)
    if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
        raise RuntimeError(f"Output profiler tidak valid: {stdout[:500]}")
    raw_json = stdout[start_idx + len(PROFILE_START_MARKER) : end_idx].strip()
    return json.loads(raw_json)


async def profile_dataset_in_sandbox(
    filename: str,
    dataset_bytes: bytes,
    sandbox: SandboxRunner,
    timeout_seconds: int = 30,
) -> ProfileResult:
    """Menjalankan UC-05 (Membuat profil data otomatis) di dalam sandbox terisolasi."""
    validate_dataset_upload(filename, len(dataset_bytes))

    async with sandbox:
        await sandbox.start(dataset_filename=filename, dataset_bytes=dataset_bytes)
        exec_result = await sandbox.run_code(PROFILER_SCRIPT, timeout_seconds=timeout_seconds)

    if not exec_result.success:
        raise RuntimeError(
            f"Gagal membuat profil data otomatis di sandbox: {exec_result.stderr or exec_result.stdout}"
        )

    payload = _extract_profile_payload(exec_result.stdout)
    return ProfileResult(
        row_count=int(payload["row_count"]),
        column_count=int(payload["column_count"]),
        profile_json=payload["profile"],
    )
