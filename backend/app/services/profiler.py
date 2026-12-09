import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.sandbox.base import SandboxRunner

ALLOWED_EXTENSIONS = {".csv", ".xlsx"}
PROFILE_START_MARKER = "__TELISIK_PROFILE_START__"
PROFILE_END_MARKER = "__TELISIK_PROFILE_END__"
PROFILER_MAX_OUTPUT_CHARS = 250_000

PROFILER_SCRIPT = rf"""
import json
import math
import re

import numpy as np
import pandas as pd

ID_LIKE_COL_RE = re.compile(
    r"(?:^|[_\s\-.])(id|no|nomor|wa|whatsapp|hp|telp|telepon|phone|nim|nik|ktp|kode|code|trx|invoice)(?:$|[_\s\-.])",
    re.IGNORECASE,
)
MAX_STRING_LEN = 160
MAX_TOP_KEY_LEN = 80
MAX_PROFILED_COLUMNS = 100
MAX_SAMPLE_COLUMNS = 40

def is_identifier_column(col_name: str, series: pd.Series, total_rows: int) -> bool:
    if ID_LIKE_COL_RE.search(str(col_name)):
        return True
    if total_rows >= 20 and pd.api.types.is_integer_dtype(series):
        non_null = series.dropna()
        if len(non_null) > 0 and (non_null.nunique() / len(non_null)) > 0.95 and float(non_null.min()) >= 10000:
            return True
    return False

def clean_val(v, max_len: int = MAX_STRING_LEN):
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
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "isoformat"):
        return v.isoformat()
    text = str(v)
    if len(text) > max_len:
        return text[:max_len] + "…"
    return text

if df is None:
    if _TELISIK_LOAD_ERROR:
        raise ValueError(_TELISIK_LOAD_ERROR)
    df = load_telisik_df(DATA_PATH)

row_count = int(len(df))
column_count = int(len(df.columns))
if row_count > 0:
    try:
        duplicate_rows_count = int(df.duplicated().sum())
    except TypeError:
        duplicate_rows_count = int(df.astype(str).duplicated().sum())
else:
    duplicate_rows_count = 0

columns_profile = []
outlier_row_mask = pd.Series(False, index=df.index)
missing_columns_count = 0
non_id_numeric_indices = []
seen_col_names = {{}}
display_col_names = []

for col_idx, raw_col in enumerate(df.columns):
    base_name = str(raw_col)
    if base_name in seen_col_names:
        seen_col_names[base_name] += 1
        col_label = f"{{base_name}} ({{seen_col_names[base_name]}})"
    else:
        seen_col_names[base_name] = 0
        col_label = base_name
    display_col_names.append(col_label)

    series = df.iloc[:, col_idx]
    missing_count = int(series.isna().sum())
    if missing_count > 0:
        missing_columns_count += 1
    missing_pct = round((missing_count / row_count) * 100, 2) if row_count > 0 else 0.0
    try:
        unique_count = int(series.nunique(dropna=True))
    except TypeError:
        unique_count = int(series.dropna().astype(str).nunique())

    stats = {{}}
    outlier_count = 0
    is_num = pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)
    if is_num:
        non_null = series.dropna()
        is_id = is_identifier_column(base_name, series, row_count)
        if len(non_null) > 0:
            if not is_id:
                non_id_numeric_indices.append((col_idx, col_label))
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
        stats = {{
            "top_values": {{
                clean_val(str(k), max_len=MAX_TOP_KEY_LEN): int(v)
                for k, v in top_counts.items()
            }}
        }}

    if col_idx < MAX_PROFILED_COLUMNS:
        columns_profile.append({{
            "name": col_label,
            "dtype": str(series.dtype),
            "missing_count": missing_count,
            "missing_pct": missing_pct,
            "unique_count": unique_count,
            "stats": stats,
            "outlier_count": outlier_count,
        }})

strong_correlations = []
if len(non_id_numeric_indices) >= 2 and row_count >= 3:
    corr_cols = [label for _, label in non_id_numeric_indices[:50]]
    corr_df = pd.DataFrame({{
        label: pd.to_numeric(df.iloc[:, idx], errors="coerce")
        for idx, label in non_id_numeric_indices[:50]
    }})
    corr_matrix = corr_df.corr(numeric_only=True)
    for i in range(len(corr_cols)):
        for j in range(i + 1, len(corr_cols)):
            r_val = corr_matrix.iloc[i, j]
            if pd.notna(r_val) and abs(float(r_val)) >= 0.7:
                strong_correlations.append({{
                    "col_a": corr_cols[i],
                    "col_b": corr_cols[j],
                    "r": round(float(r_val), 4),
                }})
    strong_correlations.sort(key=lambda item: abs(item["r"]), reverse=True)
    strong_correlations = strong_correlations[:20]

sample_slice = df.iloc[:5, :MAX_SAMPLE_COLUMNS]
sample_col_labels = display_col_names[:MAX_SAMPLE_COLUMNS]
sample_rows = []
for row_idx in range(len(sample_slice)):
    row_dict = {{}}
    for c_idx, label in enumerate(sample_col_labels):
        row_dict[label] = clean_val(sample_slice.iloc[row_idx, c_idx])
    sample_rows.append(row_dict)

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
    """Validasi ekstensi (CSV/XLSX) dan batas ukuran unggah sesuai Dokumen Desain (20 MB)."""
    settings = get_settings()
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Format file '{ext or 'tanpa ekstensi'}' tidak didukung. Gunakan file CSV atau Excel (.csv, .xlsx)."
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
        exec_result = await sandbox.run_code(
            PROFILER_SCRIPT,
            timeout_seconds=timeout_seconds,
            max_output_chars=PROFILER_MAX_OUTPUT_CHARS,
        )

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
