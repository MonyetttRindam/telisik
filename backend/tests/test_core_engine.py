import json
import os
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.agents.graph import build_analysis_graph, extract_json_object
from app.agents.state import AgentState
from app.agents.verifier import verify_insight_numbers
from app.main import app as fastapi_app
from app.sandbox.local_runner import LocalSubprocessRunner
from app.services.profiler import profile_dataset_in_sandbox, validate_dataset_upload

SAMPLE_SALES_CSV = (
    b"bulan,produk,qty,harga_satuan,total\n"
    b"Januari,Kopi,100,20000,2000000\n"
    b"Januari,Teh,60,15000,900000\n"
    b"Februari,Kopi,120,20000,2400000\n"
    b"Februari,Teh,50,15000,750000\n"
    b"Maret,Kopi,110,20000,2200000\n"
    b"Maret,Teh,,15000,825000\n"
    b"April,Kopi,115,20000,2300000\n"
    b"April,Teh,55,15000,825000\n"
    b"Mei,Kopi,105,20000,2100000\n"
    b"Mei,Kopi,105,20000,2100000\n"
    b"Juni,Kopi,900,20000,18000000\n"
)


class ScriptedFakeLLM:
    """Fake async LLM deterministik untuk menguji alur penuh LangGraph tanpa biaya API."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    async def ainvoke(self, messages: list[Any]) -> AIMessage:
        self.calls.append(str(messages[-1].content))
        if not self._responses:
            raise AssertionError("ScriptedFakeLLM kehabisan respons yang disiapkan.")
        return AIMessage(content=self._responses.pop(0))


def test_dataset_upload_validation() -> None:
    validate_dataset_upload("penjualan.csv", 1024)
    validate_dataset_upload("laporan.xlsx", 2048)

    with pytest.raises(ValueError, match="Format file"):
        validate_dataset_upload("dokumen.pdf", 1024)

    with pytest.raises(ValueError, match="kosong"):
        validate_dataset_upload("kosong.csv", 0)

    with pytest.raises(ValueError, match="melebihi batas"):
        validate_dataset_upload("besar.csv", 25 * 1024 * 1024)


@pytest.mark.asyncio
async def test_local_sandbox_executes_chart_hides_secrets_and_enforces_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-do-not-leak")

    async with LocalSubprocessRunner() as sandbox:
        await sandbox.start("penjualan.csv", SAMPLE_SALES_CSV)

        # 1. Pastikan env var rahasia backend tidak bocor ke child process
        res_env = await sandbox.run_code("import os\nprint(os.environ.get('GEMINI_API_KEY', 'SAFE'))")
        assert res_env.success is True
        assert res_env.stdout == "SAFE"

        # 2. Pastikan pandas + matplotlib menghasilkan output dan file PNG valid
        chart_code = """
import pandas as pd
import matplotlib.pyplot as plt

df = pd.read_csv(DATA_PATH)
totals = df.groupby("produk")["total"].sum()
print(totals.to_dict())

ax = totals.plot(kind="bar", title="Total Penjualan per Produk")
plt.tight_layout()
plt.savefig("chart_test.png", dpi=100)
plt.close()
"""
        res_chart = await sandbox.run_code(chart_code)
        assert res_chart.success is True, res_chart.stderr
        assert "Kopi" in res_chart.stdout
        assert len(res_chart.charts) == 1
        chart_name, chart_bytes = res_chart.charts[0]
        assert chart_name == "chart_test.png"
        assert chart_bytes.startswith(b"\x89PNG")

        # 3. Pastikan timeout menghentikan infinite loop dengan bersih
        res_timeout = await sandbox.run_code("import time\ntime.sleep(5)", timeout_seconds=1)
        assert res_timeout.success is False
        assert "TimeoutError" in res_timeout.stderr


@pytest.mark.asyncio
async def test_auto_profiler_in_sandbox() -> None:
    sandbox = LocalSubprocessRunner()
    profile = await profile_dataset_in_sandbox("penjualan.csv", SAMPLE_SALES_CSV, sandbox)

    assert profile.row_count == 11
    assert profile.column_count == 5

    summary = profile.profile_json["summary"]
    assert summary["missing_columns_count"] == 1  # kolom qty punya 1 NaN
    assert summary["duplicate_rows_count"] == 1  # baris Mei Kopi duplikat
    assert summary["outlier_rows_count"] >= 1  # baris Juni qty=900 outlier
    assert summary["strong_correlations_count"] >= 1  # qty vs total berkorelasi sangat kuat

    col_names = [c["name"] for c in profile.profile_json["columns"]]
    assert col_names == ["bulan", "produk", "qty", "harga_satuan", "total"]
    assert len(profile.profile_json["sample_rows"]) == 5


def test_numeric_grounding_verifier() -> None:
    stdouts = ["Total Kopi: 31100000\nTotal Teh: 3300000\nRasio Kopi: 0.9041"]

    # Semua angka cocok (termasuk format jutaan & persentase dari proporsi 0.9041 -> 90.4%)
    ok = verify_insight_numbers(
        "Penjualan Kopi mencapai 31,1 juta (90,4%) dibanding Teh sebesar 3.300.000.",
        step_stdouts=stdouts,
    )
    assert ok.passed is True
    assert ok.ungrounded_numbers == []

    # Angka halusinasi 777500 harus tertangkap
    bad = verify_insight_numbers(
        "Penjualan Kopi mencapai 31.100.000, sedangkan produk Baru menyumbang 777500.",
        step_stdouts=stdouts,
    )
    assert bad.passed is False
    assert "777500" in bad.ungrounded_numbers


@pytest.mark.asyncio
async def test_langgraph_multi_agent_retry_chart_and_anti_hallucination() -> None:
    # 1. Buat profil nyata dulu
    profiler_sb = LocalSubprocessRunner()
    profile_res = await profile_dataset_in_sandbox("penjualan.csv", SAMPLE_SALES_CSV, profiler_sb)

    # 2. Siapkan respons LLM yang mensimulasikan:
    #    - Planner: 2 langkah (agregasi + grafik)
    #    - Coder langkah 1 percobaan 1: sengaja error KeyError
    #    - Coder langkah 1 percobaan 2: kode benar mencetak total Kopi & Teh
    #    - Coder langkah 2 percobaan 1: kode bikin chart_step_2.png
    #    - Reviewer percobaan 1: sengaja halusinasi angka 888999 -> tertangkap verifier!
    #    - Reviewer percobaan 2 (revisi): angka 100% akurat + Mode Mentor aktif
    fake_llm = ScriptedFakeLLM(
        [
            json.dumps(
                {
                    "steps": [
                        {
                            "step_order": 1,
                            "goal": "Hitung total penjualan per produk",
                            "needs_chart": False,
                        },
                        {
                            "step_order": 2,
                            "goal": "Buat grafik batang perbandingan total penjualan per produk",
                            "needs_chart": True,
                        },
                    ]
                }
            ),
            # Coder step 1 attempt 1 -> sengaja salah nama kolom
            "```python\nimport pandas as pd\ndf = pd.read_csv(DATA_PATH)\nprint(df['kolom_salah'].sum())\n```",
            # Coder step 1 attempt 2 -> perbaikan benar
            """```python
import pandas as pd
df = pd.read_csv(DATA_PATH)
summary = df.groupby('produk')['total'].sum()
for produk, val in summary.items():
    print(f"{produk}: {int(val)}")
```""",
            # Coder step 2 attempt 1 -> buat bar chart
            """```python
import pandas as pd
import matplotlib.pyplot as plt
df = pd.read_csv(DATA_PATH)
summary = df.groupby('produk')['total'].sum()
print("Grafik dibuat untuk jumlah produk:", len(summary))
summary.plot(kind='bar', title='Total Penjualan per Produk')
plt.ylabel('Total (Rp)')
plt.tight_layout()
plt.savefig('chart_step_2.png', dpi=120)
plt.close()
```""",
            # Reviewer draft 1 -> halusinasi angka 888999
            json.dumps(
                {
                    "insight": "Penjualan Kopi adalah 31100000 dan prediksi bulan depan adalah 888999.",
                    "mentor_notes": "Agregasi groupby dipakai untuk meringkas total per kategori.",
                }
            ),
            # Reviewer draft 2 (revisi anti-halusinasi) -> semua angka dari output
            json.dumps(
                {
                    "insight": "Total penjualan tertinggi adalah Kopi sebesar 31.100.000, jauh di atas Teh sebesar 3.300.000.",
                    "mentor_notes": "Langkah 1 menggunakan groupby sum agar tiap produk terukur objektif, lalu langkah 2 memvisualisasikannya dengan bar chart agar selisih antar kategori langsung terlihat.",
                }
            ),
        ]
    )

    events: list[tuple[str, dict[str, Any]]] = []
    persisted_steps: list[dict[str, Any]] = []
    uploaded_charts: list[tuple[int, str, int]] = []

    async def on_event(name: str, data: dict[str, Any]) -> None:
        events.append((name, data))

    async def on_persist_step(step: dict[str, Any]) -> str:
        persisted_steps.append(step)
        return f"db-step-{len(persisted_steps)}"

    async def on_upload_chart(step_order: int, name: str, raw: bytes) -> tuple[str, str]:
        uploaded_charts.append((step_order, name, len(raw)))
        return f"charts/{name}", f"/api/files/charts/{name}"

    async with LocalSubprocessRunner() as sandbox:
        await sandbox.start("penjualan.csv", SAMPLE_SALES_CSV)
        graph = build_analysis_graph(
            llm=fake_llm,  # type: ignore[arg-type]
            sandbox=sandbox,
            max_code_retries=3,
            timeout_seconds=20,
            on_event=on_event,
            on_persist_step=on_persist_step,
            on_upload_chart=on_upload_chart,
        )

        initial_state: AgentState = {
            "session_id": str(uuid4()),
            "assistant_message_id": str(uuid4()),
            "user_query": "Produk mana yang paling besar total penjualannya?",
            "mentor_mode": True,
            "dataset_filename": "penjualan.csv",
            "profile_json": profile_res.profile_json,
            "chat_history": [],
            "verification_retries": 0,
            "needs_reviewer_revision": False,
        }

        final_state = await graph.ainvoke(initial_state)

    assert final_state["verification_passed"] is True
    assert "31.100.000" in final_state["final_insight"]
    assert "888999" not in final_state["final_insight"]
    assert final_state["mentor_notes"] is not None
    assert "groupby" in final_state["mentor_notes"]

    # Pastikan urutan event SSE sesuai kontrak Blueprint Bagian 6
    event_names = [name for name, _ in events]
    assert event_names == [
        "planner_done",
        "coder_running",  # step 1 attempt 1 (writing)
        "step_result",  # step 1 attempt 1 (error)
        "coder_running",  # step 1 attempt 2 (fixing)
        "step_result",  # step 1 attempt 2 (success)
        "coder_running",  # step 2 attempt 1 (writing)
        "step_result",  # step 2 attempt 1 (success + chart)
        "reviewer_done",  # setelah revisi anti-halusinasi lulus
    ]

    # Pastikan retry dan chart terekam
    assert events[2][1]["status"] == "error"
    assert events[3][1]["status"] == "fixing"
    assert events[4][1]["status"] == "success"
    assert events[6][1]["chart_url"] == "/api/files/charts/chart_step_2.png"
    assert len(uploaded_charts) == 1
    assert uploaded_charts[0][2] > 1000  # PNG non-empty

    # Pastikan semua step tercatat (1 planner + 3 eksekusi coder + 1 reviewer = 5)
    assert len(persisted_steps) == 5
    assert [s["agent"] for s in persisted_steps] == [
        "planner",
        "coder",
        "coder",
        "coder",
        "reviewer",
    ]
    # Pastikan prompt revisi ke Reviewer memang menyebut angka halusinasi 888999
    assert "888999" in fake_llm.calls[-1]


def test_extract_json_handles_raw_newline_inside_string() -> None:
    raw = '```json\n{\n  "insight": "Kuartil 7\n5% adalah 4.7432.",\n  "mentor_notes": "Penjelasan\nmentor."\n}\n```'
    parsed = extract_json_object(raw)
    assert "4.7432" in parsed["insight"]
    assert "Penjelasan" in parsed["mentor_notes"]


@pytest.mark.asyncio
async def test_profiler_skips_phone_and_id_columns_and_handles_semicolon_csv() -> None:
    wa_csv = (
        b"no;nama;kelas;nomor_wa\n"
        b"1;Budi;TK-47-01;6281234567890\n"
        b"2;Ani;TK-47-01;6281298765432\n"
        b"3;Cici;TK-47-02;6285711122233\n"
        b"4;Dodi;TK-47-02;62899999999999\n"
        b"5;Eka;TK-47-01;6281111111111\n"
    )
    sandbox = LocalSubprocessRunner()
    profile = await profile_dataset_in_sandbox("nomor-wa-pendaftar.csv", wa_csv, sandbox)
    assert profile.row_count == 5
    assert profile.column_count == 4
    assert profile.profile_json["summary"]["outlier_rows_count"] == 0

    # Pastikan preamble langsung menyediakan DATA_PATH, os.environ['TELISIK_DATA_PATH'], dan df
    async with LocalSubprocessRunner() as sb2:
        await sb2.start("nomor-wa-pendaftar.csv", wa_csv)
        res = await sb2.run_code(
            "import os\nprint(bool(os.environ.get('TELISIK_DATA_PATH')), len(df), list(df.columns))"
        )
        assert res.success is True, res.stderr
        assert "True 5 ['no', 'nama', 'kelas', 'nomor_wa']" in res.stdout


@pytest.mark.asyncio
async def test_chat_mode_skips_sandbox_for_greetings() -> None:
    fake_llm = ScriptedFakeLLM(
        [
            json.dumps({"mode": "chat", "steps": []}),
            json.dumps(
                {
                    "insight": "Halo! Dataset `nomor-wa-pendaftar.csv` sudah siap dianalisis.",
                    "mentor_notes": None,
                }
            ),
        ]
    )

    sandbox_called = False

    async def fail_if_sandbox_started() -> None:
        nonlocal sandbox_called
        sandbox_called = True
        raise AssertionError("Sandbox tidak boleh dinyalakan pada mode chat!")

    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(name: str, data: dict[str, Any]) -> None:
        events.append((name, data))

    graph = build_analysis_graph(
        llm=fake_llm,  # type: ignore[arg-type]
        sandbox=LocalSubprocessRunner(),
        on_event=on_event,
        ensure_sandbox_ready=fail_if_sandbox_started,
    )

    final_state = await graph.ainvoke(
        {
            "session_id": str(uuid4()),
            "assistant_message_id": str(uuid4()),
            "user_query": "halo",
            "mentor_mode": False,
            "dataset_filename": "nomor-wa-pendaftar.csv",
            "profile_json": {"summary": {}},
            "chat_history": [],
            "verification_retries": 0,
            "needs_reviewer_revision": False,
        }
    )

    assert sandbox_called is False
    assert final_state["route_mode"] == "chat"
    assert final_state["verification_passed"] is None
    assert "Halo!" in final_state["final_insight"]
    assert [e[0] for e in events] == ["reviewer_done"]
    assert events[0][1]["verified"] is None


def test_protected_core_endpoints_require_jwt() -> None:
    client = TestClient(fastapi_app)
    sid = uuid4()

    resp_msg = client.post(f"/api/sessions/{sid}/messages", json={"content": "halo"})
    assert resp_msg.status_code == 401

    resp_ds = client.post(
        f"/api/sessions/{sid}/datasets",
        files={"file": ("test.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert resp_ds.status_code == 401
    assert os.environ.get("APP_ENV", "development") in {"development", "staging", "production"}
