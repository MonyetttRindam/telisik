import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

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

SALES_CSV = (
    b"bulan,produk,qty,total\n"
    b"Januari,Kopi,100,2000000\n"
    b"Januari,Teh,60,900000\n"
    b"Februari,Kopi,120,2400000\n"
    b"Februari,Teh,50,750000\n"
)


class FakeIntegrationLLM:
    def __init__(self) -> None:
        self._responses = [
            json.dumps(
                {
                    "steps": [
                        {
                            "step_order": 1,
                            "goal": "Hitung total penjualan per produk dan tampilkan grafik batang",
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

totals.plot(kind="bar", title="Total Penjualan")
plt.tight_layout()
plt.savefig("chart_step_1.png", dpi=100)
plt.close()
```""",
            json.dumps(
                {
                    "insight": "Penjualan Kopi mencapai 4.400.000, lebih tinggi dari Teh sebesar 1.650.000.",
                    "mentor_notes": "Agregasi groupby sum dipakai agar total per kategori dibandingkan secara adil.",
                }
            ),
        ]

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        return AIMessage(content=self._responses.pop(0))


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    parsed: list[tuple[str, dict[str, Any]]] = []
    for frame in raw_body.split("\n\n"):
        event_name = ""
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if event_name and data_lines:
            parsed.append((event_name, json.loads("\n".join(data_lines))))
    return parsed


@pytest.mark.asyncio
async def test_full_auth_sessions_dataset_sse_and_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_telisik.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    storage = LocalStorageService(base_dir=str(tmp_path / "storage"))
    fake_llm = FakeIntegrationLLM()

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as db_session:
            yield db_session

    fastapi_app.dependency_overrides[get_db] = override_get_db
    fastapi_app.dependency_overrides[get_storage] = lambda: storage
    fastapi_app.dependency_overrides[get_datasets_sandbox] = lambda: LocalSubprocessRunner()
    fastapi_app.dependency_overrides[get_messages_sandbox] = lambda: LocalSubprocessRunner()
    fastapi_app.dependency_overrides[get_messages_llm] = lambda: fake_llm

    try:
        client = TestClient(fastapi_app)

        # 1. Register & duplicate check
        reg = client.post(
            "/api/auth/register",
            json={"name": "Abil Khoiri", "email": "Abil@Telisik.app", "password": "password123"},
        )
        assert reg.status_code == 201, reg.text
        token_a = reg.json()["access_token"]
        assert reg.json()["user"]["email"] == "abil@telisik.app"

        dup = client.post(
            "/api/auth/register",
            json={"name": "Duplikat", "email": "abil@telisik.app", "password": "password123"},
        )
        assert dup.status_code == 409

        # 2. Login gagal & berhasil
        bad_login = client.post(
            "/api/auth/login",
            json={"email": "abil@telisik.app", "password": "salah"},
        )
        assert bad_login.status_code == 401

        ok_login = client.post(
            "/api/auth/login",
            json={"email": "abil@telisik.app", "password": "password123"},
        )
        assert ok_login.status_code == 200
        headers_a = {"Authorization": f"Bearer {token_a}"}

        me = client.get("/api/auth/me", headers=headers_a)
        assert me.status_code == 200
        assert me.json()["name"] == "Abil Khoiri"

        # 3. Create session
        created = client.post(
            "/api/sessions",
            json={"title": "Analisis Penjualan Q1", "mentor_mode": True},
            headers=headers_a,
        )
        assert created.status_code == 201
        session_id = created.json()["id"]

        # 4. Upload dataset + auto-profiling nyata di sandbox
        upload = client.post(
            f"/api/sessions/{session_id}/datasets",
            files={"file": ("penjualan_q1.csv", SALES_CSV, "text/csv")},
            headers=headers_a,
        )
        assert upload.status_code == 201, upload.text
        ds_body = upload.json()
        assert ds_body["filename"] == "penjualan_q1.csv"
        assert ds_body["row_count"] == 4
        assert ds_body["column_count"] == 4
        assert ds_body["profile_json"]["summary"]["duplicate_rows_count"] == 0

        # 4b. Cek endpoint upload-url & complete (termasuk tolak path traversal / sesi lain)
        ticket = client.post(
            f"/api/sessions/{session_id}/datasets/upload-url",
            json={"filename": "besar.csv", "file_size": 10 * 1024 * 1024},
            headers=headers_a,
        )
        assert ticket.status_code == 200
        assert ticket.json()["mode"] == "proxy"  # LocalStorageService -> fallback proxy
        assert ticket.json()["storage_path"].startswith(f"sessions/{session_id}/datasets/")

        bad_complete = client.post(
            f"/api/sessions/{session_id}/datasets/complete",
            json={"storage_path": "sessions/other-session/datasets/steal.csv", "filename": "x.csv"},
            headers=headers_a,
        )
        assert bad_complete.status_code == 400

        # Simulasikan file sudah berada di storage lalu panggil /complete
        direct_path = ticket.json()["storage_path"]
        await storage.upload_bytes(direct_path, SALES_CSV, "text/csv")
        ok_complete = client.post(
            f"/api/sessions/{session_id}/datasets/complete",
            json={"storage_path": direct_path, "filename": "besar.csv"},
            headers=headers_a,
        )
        assert ok_complete.status_code == 201, ok_complete.text
        assert ok_complete.json()["row_count"] == 4

        # 5. Kirim pertanyaan via SSE endpoint & cek semua event
        sse_resp = client.post(
            f"/api/sessions/{session_id}/messages",
            json={"content": "Bandingkan total penjualan tiap produk", "mentor_mode": True},
            headers=headers_a,
        )
        assert sse_resp.status_code == 200
        assert "text/event-stream" in sse_resp.headers["content-type"]

        events = _parse_sse_events(sse_resp.text)
        names = [e[0] for e in events]
        assert names == [
            "session_ack",
            "planner_done",
            "coder_running",
            "step_result",
            "reviewer_done",
            "done",
        ]
        reviewer_payload = events[4][1]
        assert reviewer_payload["verified"] is True
        assert "4.400.000" in reviewer_payload["insight"]
        assert reviewer_payload["mentor_notes"] is not None

        # 6. Reload detail sesi & pastikan semua pesan, agent_steps, dan chart_url tersimpan
        detail = client.get(f"/api/sessions/{session_id}", headers=headers_a)
        assert detail.status_code == 200
        detail_body = detail.json()
        assert len(detail_body["datasets"]) == 2
        assert len(detail_body["messages"]) == 2
        assistant_msg = detail_body["messages"][1]
        assert assistant_msg["role"] == "assistant"
        assert "4.400.000" in assistant_msg["content"]
        assert len(assistant_msg["agent_steps"]) == 3  # planner, coder, reviewer
        coder_step = assistant_msg["agent_steps"][1]
        assert coder_step["chart_url"] is not None
        assert coder_step["chart_url"].startswith("/api/files/")

        # 7. Pencarian sesi + preview chart URL
        listed = client.get("/api/sessions?q=penjualan", headers=headers_a)
        assert listed.status_code == 200
        assert len(listed.json()) == 1
        assert listed.json()[0]["dataset_filename"] == "besar.csv"
        assert listed.json()[0]["preview_chart_url"] is not None

        # 8. Isolasi user lain: user B tidak boleh akses sesi user A
        reg_b = client.post(
            "/api/auth/register",
            json={"name": "User Lain", "email": "lain@telisik.app", "password": "password123"},
        )
        headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
        assert client.get(f"/api/sessions/{session_id}", headers=headers_b).status_code == 404
        assert (
            client.patch(
                f"/api/sessions/{session_id}",
                json={"title": "Diretas"},
                headers=headers_b,
            ).status_code
            == 404
        )
        assert client.delete(f"/api/sessions/{session_id}", headers=headers_b).status_code == 404

        # 9. Update judul & toggle mentor_mode
        patched = client.patch(
            f"/api/sessions/{session_id}",
            json={"title": "Penjualan Q1 Final", "mentor_mode": False},
            headers=headers_a,
        )
        assert patched.status_code == 200
        assert patched.json()["title"] == "Penjualan Q1 Final"
        assert patched.json()["mentor_mode"] is False

        # 10. Hapus sesi & pastikan file storage ikut dibersihkan
        deleted = client.delete(f"/api/sessions/{session_id}", headers=headers_a)
        assert deleted.status_code == 204
        assert client.get(f"/api/sessions/{session_id}", headers=headers_a).status_code == 404
        remaining_files = [p for p in (tmp_path / "storage").rglob("*") if p.is_file()]
        assert remaining_files == []
    finally:
        fastapi_app.dependency_overrides.clear()
        await engine.dispose()
