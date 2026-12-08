import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

# Menangkap angka positif/negatif dengan format ribuan (1.240 / 1,240) atau desimal (42.3 / 42,3)
# serta opsional akhiran % atau satuan skala bahasa Indonesia (ribu/juta/miliar).
NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(-?\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|-?\d+(?:[.,]\d+)?)"
    r"(\s*%|\s*(?:ribu|juta|miliar|milyar))?"
    r"(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# Mengabaikan angka penomoran daftar seperti "1." atau "2)" di awal baris/kalimat
LIST_INDEX_PATTERN = re.compile(r"(?:^|\n)\s*\d+[.)]\s+", re.MULTILINE)
STEP_LABEL_PATTERN = re.compile(r"\b(?:langkah|step|tahap|percobaan|kolom|baris)\s+\d+\b", re.IGNORECASE)


@dataclass(slots=True)
class VerificationResult:
    passed: bool
    checked_numbers: list[str] = field(default_factory=list)
    ungrounded_numbers: list[str] = field(default_factory=list)


def _parse_number_candidates(raw_num: str) -> list[float]:
    """Menghasilkan kemungkinan nilai float dari format angka Indonesia maupun Inggris.

    Contoh:
    - "1.240" bisa berarti 1240 (ribuan ID) atau 1.24 (desimal EN)
    - "1,240" bisa berarti 1240 (ribuan EN) atau 1.24 (desimal ID)
    - "1.250,5" jelas 1250.5 (ID)
    - "1,250.5" jelas 1250.5 (EN)
    """
    candidates: set[float] = set()
    s = raw_num.strip()

    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            # Format ID: 1.250,5
            normalized = s.replace(".", "").replace(",", ".")
        else:
            # Format EN: 1,250.5
            normalized = s.replace(",", "")
        try:
            candidates.add(float(normalized))
        except ValueError:
            pass
    elif "." in s:
        # Format standar EN
        try:
            candidates.add(float(s))
        except ValueError:
            pass
        # Jika pola ribuan tepat 3 digit di belakang titik (mis. 1.240 atau 1.000.000)
        parts = s.lstrip("-").split(".")
        if len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]):
            try:
                candidates.add(float(s.replace(".", "")))
            except ValueError:
                pass
    elif "," in s:
        # Desimal ID: 42,3
        try:
            candidates.add(float(s.replace(",", ".")))
        except ValueError:
            pass
        # Ribuan EN: 1,240
        parts = s.lstrip("-").split(",")
        if len(parts) >= 2 and all(len(p) == 3 for p in parts[1:]):
            try:
                candidates.add(float(s.replace(",", "")))
            except ValueError:
                pass
    else:
        try:
            candidates.add(float(s))
        except ValueError:
            pass

    return [v for v in candidates if not math.isnan(v) and not math.isinf(v)]


def _extract_grounded_floats(corpus: str) -> list[float]:
    values: set[float] = set()
    for match in NUMBER_PATTERN.finditer(corpus):
        raw = match.group(1)
        for val in _parse_number_candidates(raw):
            values.add(val)
    return list(values)


def _is_close_to_any(target: float, grounded: list[float]) -> bool:
    for g in grounded:
        if math.isclose(target, g, rel_tol=0.002, abs_tol=0.02):
            return True
    return False


def verify_insight_numbers(
    insight_text: str,
    step_stdouts: list[str],
    profile_json: dict[str, Any] | None = None,
    user_query: str = "",
) -> VerificationResult:
    """Lapisan 1 anti-halusinasi angka: cocokkan setiap angka di insight dengan hasil eksekusi kode."""
    corpus_parts = list(step_stdouts)
    if profile_json:
        corpus_parts.append(json.dumps(profile_json, ensure_ascii=False))
    if user_query:
        corpus_parts.append(user_query)

    grounded_floats = _extract_grounded_floats("\n".join(corpus_parts))

    # Bersihkan penomoran daftar & label langkah sebelum mengekstrak angka analitik
    sanitized = LIST_INDEX_PATTERN.sub(" ", insight_text)
    sanitized = STEP_LABEL_PATTERN.sub(" ", sanitized)

    checked: list[str] = []
    ungrounded: list[str] = []

    scale_map = {
        "ribu": 1_000.0,
        "juta": 1_000_000.0,
        "miliar": 1_000_000_000.0,
        "milyar": 1_000_000_000.0,
    }

    for match in NUMBER_PATTERN.finditer(sanitized):
        raw_num = match.group(1)
        suffix = (match.group(2) or "").strip().lower()
        display = f"{raw_num}{match.group(2) or ''}".strip()

        candidates = _parse_number_candidates(raw_num)
        if not candidates:
            continue

        # Abaikan bilangan bulat sangat kecil (0, 1, 2, 3) yang sering muncul sebagai kata bantu
        # seperti "2 faktor utama" atau "top 3 produk" kecuali berbentuk persentase/desimal.
        if not suffix and "." not in raw_num and "," not in raw_num and all(0 <= abs(c) <= 5 for c in candidates):
            continue

        checked.append(display)

        expanded_targets: list[float] = []
        for c in candidates:
            expanded_targets.append(c)
            if suffix == "%":
                # Output kode bisa berbentuk proporsi (0.423) sementara narasi menulis 42.3%
                expanded_targets.append(c / 100.0)
            elif suffix in scale_map:
                expanded_targets.append(c * scale_map[suffix])

        if (
            not any(_is_close_to_any(t, grounded_floats) for t in expanded_targets)
            and display not in ungrounded
        ):
            ungrounded.append(display)

    return VerificationResult(
        passed=len(ungrounded) == 0,
        checked_numbers=checked,
        ungrounded_numbers=ungrounded,
    )
