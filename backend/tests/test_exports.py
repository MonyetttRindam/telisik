import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import nbformat
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.api.datasets import get_sandbox as get_datasets_sandbox
from app.api.deps import get_storage
from app.api.messages import get_llm as get_messages_llm
from app.api.messages import get_sandbox as get_messages_sandbox
from app.core.database import Base, get_db
from app.core.storage import LocalStorageService
from app.main import app as fastapi_app
from app.sandbox.local_runner import LocalSubprocessRunner

SAMPLE_CSV = (
    b"bulan,produk,qty,total\n"
    b"Januari,Kopi,100,2000000\n"
    b"Januari,Teh,60,900000\n"
    b"Februari,Kopi,120,2400000\n"
    b"Februari,Teh,50,750000\n"
)


class FakeExportLLM:
    def __init__(self) -> None:
        self._responses = [
            json.dumps(
                {
                    "steps": [
                        {
                            "step_order": 1,
                            "goal": "Hitung penjualan Kopi & Teh (< 5 juta) dan buat bar chart",
                            "needs_chart": True,
                        }
                    ]
                }
            ),
            """```python
import pandas as pd
import matplotlib.pyplot as plt

df = pd.read_csv(DATA_PATH)
totals = df.groupby("produk")["total"].sum()
for k, v in totals.items():
    print(f"{k}: {int(v)}")

totals.plot(kind="bar", title="Penjualan Kopi & Teh")
plt.tight_layout()
plt.savefig("chart_step_1.png", dpi=100)
plt.close()
```""",
            json.dumps(
                {
                    "insight": "**Kopi** mencatat total `4.400.000` (> 2x dari **Teh** sebesar `1.650.000`).",
                    "mentor_notes": "Bar chart dipilih karena kita membandingkan total antar kategori diskrit (Kopi & Teh).",
                }
            ),
        ]

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        return AIMessage(content=self._responses.pop(0))


@pytest.mark.asyncio
async def test_export_ipynb_and_pdf_end_to_end_and_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_exports.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    storage = LocalStorageService(base_dir=str(tmp_path / "storage"))

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as db_session:
            yield db_session

    fastapi_app.dependency_overrides[get_db] = override_get_db
    fastapi_app.dependency_overrides[get_storage] = lambda: storage
    fastapi_app.dependency_overrides[get_datasets_sandbox] = lambda: LocalSubprocessRunner()
    fastapi_app.dependency_overrides[get_messages_sandbox] = lambda: LocalSubprocessRunner()
    fastapi_app.dependency_overrides[get_messages_llm] = lambda: FakeExportLLM()

    try:
        client = TestClient(fastapi_app)

        # Register user A + buat sesi + upload CSV + jalankan 1 pertanyaan analisis
        reg = client.post(
            "/api/auth/register",
            json={"name": "Abil", "email": "export@telisik.app", "password": "password123"},
        )
        headers_a = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        sid = client.post(
            "/api/sessions",
            json={"title": "Analisis Penjualan Q3", "mentor_mode": True},
            headers=headers_a,
        ).json()["id"]

        up = client.post(
            f"/api/sessions/{sid}/datasets",
            files={"file": ("penjualan.csv", SAMPLE_CSV, "text/csv")},
            headers=headers_a,
        )
        assert up.status_code == 201

        msg = client.post(
            f"/api/sessions/{sid}/messages",
            json={"content": "Bandingkan Kopi & Teh (< 5 juta)?", "mentor_mode": True},
            headers=headers_a,
        )
        assert msg.status_code == 200

        # 1. Export .ipynb (semua checkbox aktif)
        exp_nb = client.post(
            f"/api/sessions/{sid}/exports",
            json={
                "format": "ipynb",
                "include_code": True,
                "include_charts": True,
                "include_mentor": True,
            },
            headers=headers_a,
        )
        assert exp_nb.status_code == 201, exp_nb.text
        nb_dl = client.get(exp_nb.json()["download_url"], headers=headers_a)
        assert nb_dl.status_code == 200
        assert "attachment;" in nb_dl.headers["content-disposition"]
        assert ".ipynb" in nb_dl.headers["content-disposition"]

        parsed_nb = nbformat.reads(nb_dl.text, as_version=4)
        nbformat.validate(parsed_nb)
        # Cek ada cell code + embedded image/png + Mode Mentor
        code_cells = [c for c in parsed_nb.cells if c.cell_type == "code"]
        assert len(code_cells) == 2  # setup cell + step 1 cell
        assert any(
            out.get("output_type") == "display_data" and "image/png" in out.get("data", {})
            for out in code_cells[1].outputs
        )
        all_md = "\n".join(c.source for c in parsed_nb.cells if c.cell_type == "markdown")
        assert "Mode Mentor" in all_md
        assert "4.400.000" in all_md

        # 2. Export PDF (cek valid %PDF-, karakter spesial < & >, serta grafik ter-embed)
        exp_pdf = client.post(
            f"/api/sessions/{sid}/exports",
            json={
                "format": "pdf",
                "include_code": True,
                "include_charts": True,
                "include_mentor": True,
            },
            headers=headers_a,
        )
        assert exp_pdf.status_code == 201, exp_pdf.text
        pdf_dl = client.get(exp_pdf.json()["download_url"], headers=headers_a)
        assert pdf_dl.status_code == 200
        assert pdf_dl.headers["content-type"].startswith("application/pdf")
        assert pdf_dl.content.startswith(b"%PDF-")
        assert len(pdf_dl.content) > 5_000  # PDF berisi teks + grafik PNG

        # 3. Export .ipynb tanpa kode & tanpa Mode Mentor (cek toggle opsi dihormati)
        exp_min = client.post(
            f"/api/sessions/{sid}/exports",
            json={
                "format": "ipynb",
                "include_code": False,
                "include_charts": False,
                "include_mentor": False,
            },
            headers=headers_a,
        )
        assert exp_min.status_code == 201
        min_nb = nbformat.reads(
            client.get(exp_min.json()["download_url"], headers=headers_a).text,
            as_version=4,
        )
        assert [c for c in min_nb.cells if c.cell_type == "code"] == []
        assert "Mode Mentor" not in "\n".join(c.source for c in min_nb.cells)

        # 4. Isolasi user lain tidak bisa unduh export milik user A
        reg_b = client.post(
            "/api/auth/register",
            json={"name": "User B", "email": "other@telisik.app", "password": "password123"},
        )
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
        assert client.get(exp_pdf.json()["download_url"], headers=headers_b).status_code == 404
    finally:
        fastapi_app.dependency_overrides.clear()
        await engine.dispose()
