import json
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from uuid import uuid4

import nbformat
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.agents.graph import build_analysis_graph
from app.agents.verifier import verify_insight_numbers
from app.api import health as health_api
from app.api.datasets import get_sandbox as get_datasets_sandbox
from app.api.deps import get_storage
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.rate_limit import rate_limiter
from app.core.storage import (
    LocalStorageService,
    extract_clean_filename,
    sanitize_storage_filename,
)
from app.main import app as fastapi_app
from app.models.agent_step import AgentStep
from app.models.dataset import Dataset
from app.models.enums import AgentName, MessageRole, StepStatus
from app.models.message import Message
from app.models.session import AnalysisSession
from app.sandbox.local_runner import LocalSubprocessRunner
from app.services.exporter import ExportOptions, generate_ipynb_bytes, generate_pdf_bytes
from app.services.profiler import profile_dataset_in_sandbox, validate_dataset_upload


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


def test_production_config_guardrails() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            app_env="production",
            jwt_secret_key="dev-insecure-secret-change-in-production",
            sandbox_provider="e2b",
            storage_provider="local",
        )

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            app_env="production",
            jwt_secret_key="terlalu-pendek",
            sandbox_provider="e2b",
            storage_provider="local",
        )

    with pytest.raises(ValidationError, match="SANDBOX_PROVIDER=local"):
        Settings(
            app_env="production",
            jwt_secret_key="a" * 40,
            sandbox_provider="local",
            storage_provider="local",
        )

    with pytest.raises(ValidationError, match="SUPABASE_URL"):
        Settings(
            app_env="production",
            jwt_secret_key="a" * 40,
            sandbox_provider="e2b",
            storage_provider="supabase",
            supabase_url="",
            supabase_service_role_key="",
        )

    valid = Settings(
        app_env="production",
        jwt_secret_key="a" * 40,
        sandbox_provider="e2b",
        storage_provider="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="sb_secret_dummy",
    )
    assert valid.app_env == "production"


@pytest.mark.asyncio
async def test_local_storage_blocks_sibling_path_traversal_and_files_require_auth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_dir = tmp_path / "storage"
    sibling_dir = tmp_path / "storage_evil"
    sibling_dir.mkdir(parents=True)
    (sibling_dir / "secret.txt").write_text("RAHASIA", encoding="utf-8")

    storage = LocalStorageService(base_dir=str(base_dir))
    with pytest.raises(ValueError, match="Invalid storage object path"):
        await storage.download_bytes("../storage_evil/secret.txt")

    stored = await storage.upload_bytes("sessions/demo/charts/chart.png", b"\x89PNGdemo", "image/png")
    signed_url = await storage.get_download_url(stored)
    assert "?token=" in signed_url

    monkeypatch.setenv("STORAGE_PROVIDER", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(base_dir))
    get_settings.cache_clear()
    try:
        client = TestClient(fastapi_app)
        # Tanpa token -> 401 Unauthorized
        assert client.get(f"/api/files/{stored}").status_code == 401
        # Token salah -> 401
        assert client.get(f"/api/files/{stored}?token=invalid").status_code == 401
        # Signed token valid -> 200 OK
        ok = client.get(signed_url)
        assert ok.status_code == 200
        assert ok.content == b"\x89PNGdemo"
    finally:
        get_settings.cache_clear()


def test_security_headers_cors_and_health_503_masking(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _failing_db() -> tuple[bool, str | None]:
        return False, "asyncpg.InvalidPasswordError: host=db.internal.secret"

    monkeypatch.setattr(health_api, "check_database_connection", _failing_db)

    client = TestClient(fastapi_app)
    resp = client.get("/api/health?check_db=true", headers={"Origin": "http://localhost:3000"})
    assert resp.status_code == 503
    assert resp.json()["status"] == "degraded"
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert "Content-Disposition" in (resp.headers.get("access-control-expose-headers") or "")


def test_filename_sanitization_and_drop_xls() -> None:
    assert extract_clean_filename(r"C:\Users\Bil\laporan penjualan.csv") == "laporan penjualan.csv"
    safe = sanitize_storage_filename(r"C:\Users\Bil\data #1 (2026) [final]?.csv")
    assert safe.endswith(".csv")
    assert "#" not in safe and "?" not in safe and "[" not in safe and "\\" not in safe

    validate_dataset_upload("valid.csv", 128)
    validate_dataset_upload("valid.xlsx", 128)
    with pytest.raises(ValueError, match="Format file"):
        validate_dataset_upload("lawas.xls", 128)


@pytest.mark.asyncio
async def test_profiler_handles_long_text_semicolon_commas_duplicates_and_id_corr() -> None:
    # 1. Teks panjang >25.000 char total tidak boleh crash truncation
    rows = ["id,deskripsi,nilai"] + [f"{i},{'panjang_' * 600},{i * 10}" for i in range(1, 12)]
    long_csv = ("\n".join(rows)).encode("utf-8")
    prof_long = await profile_dataset_in_sandbox("long_text.csv", long_csv, LocalSubprocessRunner())
    assert prof_long.row_count == 11
    assert prof_long.column_count == 3
    assert len(str(prof_long.profile_json["sample_rows"][0]["deskripsi"])) <= 165

    # 2. CSV titik-koma Indonesia dengan jumlah koma bervariasi di dalam alamat
    semi_csv = (
        b"no;nama;alamat;nomor_wa;harga\n"
        b"1;Budi;Jl. Merdeka, Bandung;6281234567890;50000\n"
        b"2;Ani;Jl. Braga, Kec. Sumur, Kota Bandung;6281234567891;60000\n"
        b"3;Cici;Jakarta Selatan;6281234567892;70000\n"
        b"4;Dodi;Jl. Dipatiukur, Coblong, Bandung;6281234567893;80000\n"
    )
    prof_semi = await profile_dataset_in_sandbox("alamat_id.csv", semi_csv, LocalSubprocessRunner())
    assert prof_semi.row_count == 4
    assert prof_semi.column_count == 5
    # Kolom no & nomor_wa tidak boleh masuk strong_correlations meski naik linier bersama harga
    assert prof_semi.profile_json["strong_correlations"] == []

    # 3. Kolom duplikat tidak crash
    dup_col_csv = b"produk,total,total\nKopi,100,200\nTeh,50,150\n"
    prof_dup = await profile_dataset_in_sandbox("dup_cols.csv", dup_col_csv, LocalSubprocessRunner())
    assert prof_dup.row_count == 2
    assert prof_dup.column_count == 3

    # 4. CSV koma dengan beberapa baris korup (jumlah kolom tidak konsisten) tetap terbaca via on_bad_lines='skip'
    corrupt_csv = (
        b"nama,kota,nilai\n"
        b"Budi,Bandung,100\n"
        b"Baris,Rusak,Ekstra,Kolom,Berlebih\n"
        b"Ani,Jakarta,200\n"
    )
    prof_corrupt = await profile_dataset_in_sandbox("corrupt.csv", corrupt_csv, LocalSubprocessRunner())
    assert prof_corrupt.column_count == 3
    assert prof_corrupt.row_count == 2


def test_verifier_scientific_notation_and_currency_prefix() -> None:
    sci_ok = verify_insight_numbers(
        "Total penjualan mencapai Rp1.250.000 (1,25 juta).",
        step_stdouts=["total: 1.25e+06"],
    )
    assert sci_ok.passed is True
    assert sci_ok.ungrounded_numbers == []

    # Angka palsu berawalan Rp tanpa spasi WAJIB tertangkap
    rp_hallucinated = verify_insight_numbers(
        "Estimasi kerugian mencapai Rp50000000 bulan depan.",
        step_stdouts=["total: 100"],
    )
    assert rp_hallucinated.passed is False
    assert "50000000" in rp_hallucinated.ungrounded_numbers


@pytest.mark.asyncio
async def test_graph_handles_null_steps_null_insight_and_passes_previous_draft() -> None:
    class EdgeCaseLLM:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self._responses = [
                # Planner mengembalikan steps: null -> tidak boleh crash TypeError
                json.dumps({"mode": "analyze", "steps": None}),
                # Coder memakai df preload
                "```python\nprint('total_kopi:', int(df['total'].sum()))\n```",
                # Reviewer draft 1 -> halusinasi angka Rp999999
                json.dumps({"insight": "Total adalah 3000 dan target Rp999999.", "mentor_notes": None}),
                # Reviewer draft 2 -> valid
                json.dumps({"insight": "Total penjualan Kopi adalah 3.000.", "mentor_notes": None}),
            ]

        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            self.calls.append(str(messages[-1].content))
            return AIMessage(content=self._responses.pop(0))

    llm = EdgeCaseLLM()
    async with LocalSubprocessRunner() as sandbox:
        await sandbox.start("mini.csv", b"produk,total\nKopi,1000\nKopi,2000\n")
        graph = build_analysis_graph(llm=llm, sandbox=sandbox, max_code_retries=2)  # type: ignore[arg-type]
        final = await graph.ainvoke(
            {
                "session_id": str(uuid4()),
                "assistant_message_id": str(uuid4()),
                "user_query": "Hitung total",
                "mentor_mode": False,
                "dataset_filename": "mini.csv",
                "profile_json": {"summary": {}},
                "chat_history": [],
                "verification_retries": 0,
                "needs_reviewer_revision": False,
            }
        )

    assert final["verification_passed"] is True
    assert "3.000" in final["final_insight"]
    # Pastikan draf sebelumnya ikut dikirim saat revisi anti-halusinasi
    assert "Draf sebelumnya:" in llm.calls[-1]
    assert "Rp999999" in llm.calls[-1]


@pytest.mark.asyncio
async def test_exported_ipynb_is_truly_executable_and_pdf_survives_long_mentor_notes() -> None:
    semi_csv = b"nama;kota;total\nBudi;Bandung;150000\nAni;Jakarta, Pusat;250000\n"
    session = AnalysisSession(id=uuid4(), user_id=uuid4(), title="Laporan Q4 & Evaluasi")
    dataset = Dataset(
        id=uuid4(),
        session_id=session.id,
        filename="penjualan & rekap (2026) sangat panjang sekali melebihi lebar kolom tabel.csv",
        storage_path="sessions/x/datasets/f.csv",
        file_size=len(semi_csv),
        row_count=2,
        column_count=3,
        profile_json={"summary": {"missing_columns_count": 0, "outlier_rows_count": 0, "duplicate_rows_count": 0, "strong_correlations_count": 0}},
    )

    user_msg = Message(id=uuid4(), session_id=session.id, role=MessageRole.USER, content="Berapa total penjualan?")
    asst_msg = Message(
        id=uuid4(),
        session_id=session.id,
        role=MessageRole.ASSISTANT,
        content=(
            "Ringkasan hasil:\n\n"
            "| Nama | Total |\n"
            "| --- | --- |\n"
            "| Budi | **150.000** |\n"
            "| Ani | **250.000** |\n\n"
            "Teks dengan **bold `overlap** aman` tetap ter-render."
        ),
    )
    coder_step = AgentStep(
        id=uuid4(),
        message_id=asst_msg.id,
        step_order=1,
        agent=AgentName.CODER,
        code="df_fresh = load_telisik_df()\nprint('SUM_TOTAL=', int(df_fresh['total'].sum()))",
        output_text="SUM_TOTAL= 400000",
        chart_path=None,
        status=StepStatus.SUCCESS,
        attempt=1,
        duration_ms=120,
    )
    long_mentor = "\n".join(
        f"Paragraf mentor {i}: " + ("Penjelasan metode EDA mendalam untuk mahasiswa. " * 25)
        for i in range(1, 15)
    )
    reviewer_step = AgentStep(
        id=uuid4(),
        message_id=asst_msg.id,
        step_order=2,
        agent=AgentName.REVIEWER,
        output_text=json.dumps({"verified": True, "mentor_notes": long_mentor}),
        status=StepStatus.SUCCESS,
        attempt=1,
        duration_ms=50,
    )
    asst_msg.agent_steps = [coder_step, reviewer_step]

    async def _no_chart(_path: str) -> bytes | None:
        return None

    opts = ExportOptions(include_code=True, include_charts=True, include_mentor=True)

    # 1. Export .ipynb dan eksekusi seluruh code cell-nya di sandbox nyata terhadap CSV titik-koma!
    ipynb_bytes = await generate_ipynb_bytes(
        session=session,
        dataset=dataset,
        messages=[user_msg, asst_msg],
        load_chart=_no_chart,
        options=opts,
    )
    nb = nbformat.reads(ipynb_bytes.decode("utf-8"), as_version=4)
    nbformat.validate(nb)
    combined_code = "\n\n".join(c.source for c in nb.cells if c.cell_type == "code")

    async with LocalSubprocessRunner() as sb:
        await sb.start("data.csv", semi_csv)
        exec_res = await sb.run_code(combined_code)
    assert exec_res.success is True, exec_res.stderr
    assert "SUM_TOTAL= 400000" in exec_res.stdout

    # 2. Export PDF dengan mentor_notes super panjang + tabel Markdown + filename dengan '&' -> tidak LayoutError
    pdf_bytes = await generate_pdf_bytes(
        session=session,
        dataset=dataset,
        messages=[user_msg, asst_msg],
        load_chart=_no_chart,
        options=opts,
    )
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 2_000


@pytest.mark.asyncio
async def test_sessions_resilient_when_chart_signing_fails_and_auth_rate_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "resilient.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    class FlakySignStorage(LocalStorageService):
        async def get_download_url(self, object_path: str, expires_in: int = 3600) -> str:
            raise RuntimeError("Supabase 404 chart missing")

    storage = FlakySignStorage(base_dir=str(tmp_path / "storage"))

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as db_session:
            yield db_session

    monkeypatch.setenv("AUTH_RATE_LIMIT_PER_MINUTE", "3")
    get_settings.cache_clear()

    fastapi_app.dependency_overrides[get_db] = override_get_db
    fastapi_app.dependency_overrides[get_storage] = lambda: storage
    fastapi_app.dependency_overrides[get_datasets_sandbox] = lambda: LocalSubprocessRunner()

    try:
        client = TestClient(fastapi_app)

        # Whitespace-only name ditolak 422
        blank_reg = client.post(
            "/api/auth/register",
            json={"name": "   ", "email": "blank@telisik.app", "password": "password123"},
        )
        assert blank_reg.status_code == 422

        reg = client.post(
            "/api/auth/register",
            json={"name": "Bil Tester", "email": "bil@telisik.app", "password": "password123"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Buat sesi + sisipkan step dengan chart_path yang gagal di-sign
        sid = client.post("/api/sessions", json={"title": "Uji Resilient"}, headers=headers).json()["id"]
        async with session_factory() as sdb:
            from uuid import UUID

            msg = Message(session_id=UUID(sid), role=MessageRole.ASSISTANT, content="Hasil")
            sdb.add(msg)
            await sdb.flush()
            sdb.add(
                AgentStep(
                    message_id=msg.id,
                    step_order=1,
                    agent=AgentName.CODER,
                    chart_path="sessions/missing/chart.png",
                    status=StepStatus.SUCCESS,
                    attempt=1,
                    duration_ms=10,
                )
            )
            await sdb.commit()

        # Dashboard & Detail TIDAK boleh 500 walau chart gagal di-sign
        list_resp = client.get("/api/sessions", headers=headers)
        assert list_resp.status_code == 200
        assert list_resp.json()[0]["preview_chart_url"] is None

        sidebar_resp = client.get("/api/sessions?include_previews=false", headers=headers)
        assert sidebar_resp.status_code == 200
        assert sidebar_resp.json()[0]["preview_chart_url"] is None

        detail_resp = client.get(f"/api/sessions/{sid}", headers=headers)
        assert detail_resp.status_code == 200
        assert detail_resp.json()["messages"][0]["agent_steps"][0]["chart_url"] is None

        # Duplicate /datasets/complete path harus ditolak 409
        ticket = client.post(
            f"/api/sessions/{sid}/datasets/upload-url",
            json={"filename": "satu.csv", "file_size": 100},
            headers=headers,
        ).json()
        await storage.upload_bytes(ticket["storage_path"], b"a,b\n1,2\n3,4\n", "text/csv")
        first_done = client.post(
            f"/api/sessions/{sid}/datasets/complete",
            json={"storage_path": ticket["storage_path"], "filename": "satu.csv"},
            headers=headers,
        )
        assert first_done.status_code == 201
        second_done = client.post(
            f"/api/sessions/{sid}/datasets/complete",
            json={"storage_path": ticket["storage_path"], "filename": "satu.csv"},
            headers=headers,
        )
        assert second_done.status_code == 409

        # Rate limit login: 3 kali lolos (401), ke-4 harus 429 + Retry-After
        for _ in range(3):
            r = client.post("/api/auth/login", json={"email": "bil@telisik.app", "password": "wrong"})
            assert r.status_code == 401
        r4 = client.post("/api/auth/login", json={"email": "bil@telisik.app", "password": "wrong"})
        assert r4.status_code == 429
        assert "retry-after" in r4.headers
    finally:
        fastapi_app.dependency_overrides.clear()
        get_settings.cache_clear()
        await engine.dispose()


@pytest.mark.asyncio
async def test_out_of_scope_short_circuits_without_sandbox_or_reviewer_llm() -> None:
    class OutOfScopeLLM:
        def __init__(self) -> None:
            self.call_count = 0

        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            self.call_count += 1
            if self.call_count > 1:
                raise AssertionError("LLM Reviewer/Coder tidak boleh dipanggil untuk out_of_scope!")
            return AIMessage(
                content=json.dumps(
                    {
                        "mode": "out_of_scope",
                        "reason": "Permintaan kode C rumah sakit berada di luar konteks EDA.",
                        "steps": [],
                    }
                )
            )

    llm = OutOfScopeLLM()
    sandbox_started = False

    async def _fail_if_sandbox() -> None:
        nonlocal sandbox_started
        sandbox_started = True
        raise AssertionError("Sandbox tidak boleh dinyalakan pada mode out_of_scope!")

    events: list[tuple[str, dict[str, Any]]] = []

    async def _on_event(name: str, data: dict[str, Any]) -> None:
        events.append((name, data))

    graph = build_analysis_graph(
        llm=llm,  # type: ignore[arg-type]
        sandbox=LocalSubprocessRunner(),
        on_event=_on_event,
        ensure_sandbox_ready=_fail_if_sandbox,
    )

    final_state = await graph.ainvoke(
        {
            "session_id": str(uuid4()),
            "assistant_message_id": str(uuid4()),
            "user_query": "Buatkan saya code berbahasa C untuk program rumah sakit sebanyak 1000 line",
            "mentor_mode": True,
            "dataset_filename": "tidak_follow_balik.xlsx",
            "profile_json": {
                "columns": [
                    {"name": "No"},
                    {"name": "Username"},
                    {"name": "Kategori"},
                ]
            },
            "chat_history": [],
            "verification_retries": 0,
            "needs_reviewer_revision": False,
        }
    )

    assert llm.call_count == 1
    assert sandbox_started is False
    assert final_state["route_mode"] == "out_of_scope"
    assert final_state["verification_passed"] is None
    assert final_state["mentor_notes"] is None
    assert "tidak_follow_balik.xlsx" in final_state["final_insight"]
    assert "Exploratory Data Analysis (EDA)" in final_state["final_insight"]
    assert [e[0] for e in events] == ["reviewer_done"]
    assert events[0][1]["verified"] is None


@pytest.mark.asyncio
async def test_planner_preserves_tail_of_long_assistant_offer_for_followup() -> None:
    captured_prompts: list[str] = []

    class CapturePlannerLLM:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            captured_prompts.append(str(messages[-1].content))
            if len(captured_prompts) == 1:
                return AIMessage(
                    content=json.dumps(
                        {
                            "mode": "analyze",
                            "steps": [
                                {
                                    "step_order": 1,
                                    "goal": "Hitung tabulasi silang jenis_inspeksi terhadap status_kepatuhan",
                                    "needs_chart": False,
                                }
                            ],
                        }
                    )
                )
            if len(captured_prompts) == 2:
                return AIMessage(
                    content="```python\nprint(df.groupby(['jenis_inspeksi', 'status_kepatuhan']).size())\n```"
                )
            return AIMessage(
                content=json.dumps(
                    {
                        "insight": "Tabulasi silang jenis inspeksi terhadap status kepatuhan berhasil dihitung.",
                        "mentor_notes": None,
                    }
                )
            )

    long_prev_assistant = (
        "Betul sekali! "
        + ("Penjelasan panjang tentang kenapa korelasi Pearson butuh kolom numerik. " * 15)
        + "\n\nMau coba kita analisis hubungan antara jenis_inspeksi dan status_kepatuhan?"
    )

    async with LocalSubprocessRunner() as sandbox:
        await sandbox.start(
            "data_mon.csv",
            b"jenis_inspeksi,status_kepatuhan\nRutin,In Compliance\nMendadak,Not In Compliance\n",
        )
        graph = build_analysis_graph(llm=CapturePlannerLLM(), sandbox=sandbox)  # type: ignore[arg-type]
        final = await graph.ainvoke(
            {
                "session_id": str(uuid4()),
                "assistant_message_id": str(uuid4()),
                "user_query": "iyaa coba",
                "mentor_mode": False,
                "dataset_filename": "data_mon.csv",
                "profile_json": {
                    "columns": [
                        {"name": "jenis_inspeksi"},
                        {"name": "status_kepatuhan"},
                    ]
                },
                "chat_history": [{"role": "assistant", "content": long_prev_assistant}],
                "verification_retries": 0,
                "needs_reviewer_revision": False,
            }
        )

    # Pastikan kalimat penawaran di ujung pesan assistant sebelumnya TIDAK terpotong di Planner
    assert "Mau coba kita analisis hubungan antara jenis_inspeksi dan status_kepatuhan?" in captured_prompts[0]
    assert final["route_mode"] == "analyze"
