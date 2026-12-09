import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from app.agents.llm import extract_message_text
from app.agents.prompts import (
    CODER_SYSTEM_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    REVIEWER_SYSTEM_PROMPT,
    build_compact_profile,
)
from app.agents.state import AgentState, StepPlan, StepResult
from app.agents.verifier import verify_insight_numbers
from app.sandbox.base import SandboxRunner

logger = logging.getLogger(__name__)

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
ChartUploadCallback = Callable[[int, str, bytes], Awaitable[tuple[str, str]]]
StepPersistCallback = Callable[[dict[str, Any]], Awaitable[str]]
SandboxReadyCallback = Callable[[], Awaitable[None]]

CODE_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def _unescape_json_fragment(raw: str) -> str:
    return (
        raw.replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace('\\"', '"')
        .replace("\\\\", "\\")
    )


def extract_json_object(raw: str) -> dict[str, Any]:
    """Parse JSON dari respons LLM meskipun dibungkus fence atau ada newline mentah di string."""
    text = raw.strip()
    fence_match = JSON_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    for candidate in (text,):
        try:
            parsed = json.loads(candidate, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1], strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # Fallback terakhir: ekstrak field "insight" dan "mentor_notes" jika JSON sedikit rusak/terpotong
    insight_match = re.search(
        r'"insight"\s*:\s*"(.*?)"\s*(?:,\s*"mentor_notes"|\s*})',
        text,
        re.DOTALL,
    )
    if insight_match:
        insight_raw = _unescape_json_fragment(insight_match.group(1))
        mentor_match = re.search(r'"mentor_notes"\s*:\s*"(.*?)"\s*}', text, re.DOTALL)
        mentor_raw = (
            _unescape_json_fragment(mentor_match.group(1))
            if mentor_match
            else None
        )
        return {"insight": insight_raw, "mentor_notes": mentor_raw}

    raise ValueError(f"Respons LLM bukan JSON valid: {raw[:300]}")


def extract_python_code(raw: str) -> str:
    """Ambil blok kode Python murni dari respons Agent Coder."""
    match = CODE_FENCE_RE.search(raw)
    if match:
        return match.group(1).strip()
    return raw.strip()


def _clip_history_text(text: str, max_chars: int) -> str:
    """Pangkas teks riwayat dengan mempertahankan awal & akhir agar tawaran follow-up tidak terpotong."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    half = max(100, (max_chars - 15) // 2)
    return f"{cleaned[:half]}\n...[ringkas]...\n{cleaned[-half:]}"


def _format_chat_history(
    chat_history: list[dict[str, str]],
    *,
    limit: int = 6,
    recent_chars: int = 1500,
    older_chars: int = 500,
) -> str:
    recent = chat_history[-limit:]
    if not recent:
        return "(belum ada riwayat)"
    lines: list[str] = []
    cutoff_recent = max(0, len(recent) - 2)
    for idx, msg in enumerate(recent):
        budget = recent_chars if idx >= cutoff_recent else older_chars
        clipped = _clip_history_text(str(msg.get("content", "")), budget)
        lines.append(f"- {msg.get('role', 'user')}: {clipped}")
    return "\n".join(lines)


def _build_out_of_scope_reply(dataset_filename: str, profile_json: dict[str, Any]) -> str:
    """Bangun pesan penolakan deterministik untuk permintaan di luar konteks EDA."""
    columns = [
        str(col.get("name"))
        for col in profile_json.get("columns", [])
        if isinstance(col, dict) and col.get("name")
    ]
    col_preview = ", ".join(f"`{c}`" for c in columns[:6])
    if len(columns) > 6:
        col_preview += f", dan {len(columns) - 6} kolom lainnya"

    lines = [
        "Maaf, **Telisik** dirancang khusus untuk **Exploratory Data Analysis (EDA)** terhadap dataset yang sedang kamu unggah, sehingga tidak dapat menjawab pertanyaan umum atau membuat kode/konten di luar analisis data.",
        "",
    ]
    if col_preview:
        lines.append(
            f"Dataset aktif saat ini adalah `{dataset_filename}` dengan kolom: {col_preview}."
        )
    else:
        lines.append(f"Dataset aktif saat ini adalah `{dataset_filename}`.")

    lines.append("")
    lines.append("Kamu bisa menanyakan hal seperti:")
    lines.append("- *\"Berikan ringkasan EDA lengkap dan temuan utamanya\"*")
    if len(columns) >= 2:
        lines.append(f"- *\"Visualisasikan distribusi atau perbandingan kolom `{columns[0]}` dan `{columns[1]}`\"*")
    elif len(columns) == 1:
        lines.append(f"- *\"Bagaimana distribusi nilai pada kolom `{columns[0]}`?\"*")
    lines.append("- *\"Cek apakah ada missing value, duplikat, atau anomali pada data ini\"*")
    return "\n".join(lines)


def build_analysis_graph(
    llm: BaseChatModel,
    sandbox: SandboxRunner,
    max_code_retries: int = 3,
    timeout_seconds: int = 30,
    llm_timeout_seconds: int = 60,
    on_event: EventCallback | None = None,
    on_persist_step: StepPersistCallback | None = None,
    on_upload_chart: ChartUploadCallback | None = None,
    ensure_sandbox_ready: SandboxReadyCallback | None = None,
):
    """Kompilasi StateGraph LangGraph untuk alur multi-agent Telisik (UC-06 s/d UC-10)."""

    async def invoke_llm(messages: list[Any]) -> Any:
        try:
            return await asyncio.wait_for(llm.ainvoke(messages), timeout=llm_timeout_seconds)
        except TimeoutError as exc:
            raise TimeoutError(
                f"Model AI tidak merespons dalam {llm_timeout_seconds} detik. Silakan coba lagi atau ganti model."
            ) from exc

    async def emit(event_name: str, data: dict[str, Any]) -> None:
        if on_event is not None:
            await on_event(event_name, data)

    async def persist_step(payload: dict[str, Any]) -> str:
        if on_persist_step is not None:
            return await on_persist_step(payload)
        return f"step-{payload.get('agent')}-{payload.get('step_order')}-{payload.get('attempt', 1)}"

    async def planner_node(state: AgentState) -> dict[str, Any]:
        start_ts = time.perf_counter()
        profile_summary = build_compact_profile(state.get("profile_json", {}))
        history_block = _format_chat_history(
            state.get("chat_history", []),
            limit=6,
            recent_chars=1500,
            older_chars=500,
        )

        user_prompt = (
            f"Dataset: {state.get('dataset_filename', 'dataset.csv')}\n"
            f"Pertanyaan pengguna: {state['user_query']}\n\n"
            f"Riwayat percakapan terakhir:\n{history_block}\n\n"
            f"Profil dataset:\n{profile_summary}"
        )

        raw_resp = await invoke_llm(
            [SystemMessage(content=PLANNER_SYSTEM_PROMPT), HumanMessage(content=user_prompt)]
        )
        duration_ms = int((time.perf_counter() - start_ts) * 1000)

        try:
            parsed = extract_json_object(extract_message_text(raw_resp))
            raw_mode = str(parsed.get("mode", "analyze") or "analyze").strip().lower()
            raw_reason = parsed.get("reason")
            refusal_reason = str(raw_reason).strip() if raw_reason else None
            candidate_steps = parsed.get("steps", [])
            raw_steps = candidate_steps if isinstance(candidate_steps, list) else []
        except (ValueError, json.JSONDecodeError, KeyError, TypeError):
            raw_mode = "analyze"
            refusal_reason = None
            raw_steps = []

        if raw_mode in {"out_of_scope", "reject", "off_topic"}:
            return {
                "route_mode": "out_of_scope",
                "refusal_reason": refusal_reason,
                "plan": [],
                "current_step_idx": 0,
                "current_attempt": 1,
                "current_code": "",
                "last_error": None,
                "step_results": [],
            }

        if raw_mode == "chat":
            return {
                "route_mode": "chat",
                "refusal_reason": None,
                "plan": [],
                "current_step_idx": 0,
                "current_attempt": 1,
                "current_code": "",
                "last_error": None,
                "step_results": [],
            }

        plan: list[StepPlan] = []
        for idx, item in enumerate(raw_steps[:4], start=1):
            if isinstance(item, dict) and item.get("goal"):
                plan.append(
                    StepPlan(
                        step_order=idx,
                        goal=str(item["goal"]).strip(),
                        needs_chart=bool(item.get("needs_chart", False)),
                    )
                )

        if not plan:
            plan = [
                StepPlan(
                    step_order=1,
                    goal=f"Analisis dataset untuk menjawab: {state['user_query']}",
                    needs_chart=True,
                )
            ]

        step_id = await persist_step(
            {
                "step_order": 0,
                "agent": "planner",
                "code": None,
                "output_text": json.dumps({"steps": plan}, ensure_ascii=False),
                "chart_path": None,
                "status": "success",
                "attempt": 1,
                "duration_ms": duration_ms,
            }
        )

        await emit(
            "planner_done",
            {
                "step_id": step_id,
                "steps": [{"step_order": s["step_order"], "goal": s["goal"]} for s in plan],
            },
        )

        return {
            "route_mode": "analyze",
            "plan": plan,
            "current_step_idx": 0,
            "current_attempt": 1,
            "current_code": "",
            "last_error": None,
            "step_results": [],
        }

    def route_after_planner(state: AgentState) -> str:
        mode = state.get("route_mode")
        if mode == "out_of_scope":
            return "reject_out_of_scope"
        if mode == "chat" or not state.get("plan"):
            return "reviewer"
        return "coder"

    async def reject_out_of_scope_node(state: AgentState) -> dict[str, Any]:
        """Short-circuit deterministik tanpa LLM Reviewer & tanpa Sandbox untuk topik non-EDA."""
        insight = _build_out_of_scope_reply(
            dataset_filename=state.get("dataset_filename", "dataset.csv"),
            profile_json=state.get("profile_json", {}),
        )
        reviewer_payload = {
            "verified": None,
            "checked_numbers": [],
            "ungrounded_numbers": [],
            "mentor_notes": None,
            "out_of_scope": True,
        }
        await persist_step(
            {
                "step_order": 1,
                "agent": "reviewer",
                "code": None,
                "output_text": json.dumps(reviewer_payload, ensure_ascii=False),
                "chart_path": None,
                "status": "success",
                "attempt": 1,
                "duration_ms": 0,
            }
        )
        await emit(
            "reviewer_done",
            {
                "insight": insight,
                "verified": None,
                "mentor_notes": None,
            },
        )
        return {
            "final_insight": insight,
            "mentor_notes": None,
            "verification_passed": None,
            "verification_retries": 0,
            "needs_reviewer_revision": False,
            "checked_numbers": [],
            "ungrounded_numbers": [],
        }

    async def coder_node(state: AgentState) -> dict[str, Any]:
        plan = state["plan"]
        idx = state["current_step_idx"]
        step = plan[idx]
        attempt = state.get("current_attempt", 1)
        last_error = state.get("last_error")

        await emit(
            "coder_running",
            {
                "step_order": step["step_order"],
                "attempt": attempt,
                "status": "fixing" if attempt > 1 else "writing",
            },
        )

        prior_outputs = "\n\n".join(
            f"[Langkah {r['step_order']} - {r['status']}]: {r['goal']}\nOutput:\n{r['stdout'][:1200]}"
            for r in state.get("step_results", [])
        )

        prompt_parts = [
            f"File dataset: {state.get('dataset_filename', 'dataset.csv')}",
            f"Pertanyaan utama pengguna: {state['user_query']}",
            f"Langkah saat ini (step_order={step['step_order']}): {step['goal']}",
            f"needs_chart: {str(step['needs_chart']).lower()}",
            f"Jika needs_chart=true, simpan grafik ke: chart_step_{step['step_order']}.png",
            f"Profil dataset:\n{build_compact_profile(state.get('profile_json', {}))}",
        ]
        if state.get("chat_history"):
            recent_context = _format_chat_history(
                state.get("chat_history", []),
                limit=2,
                recent_chars=800,
                older_chars=400,
            )
            prompt_parts.append(f"Konteks percakapan sebelumnya:\n{recent_context}")
        if prior_outputs:
            prompt_parts.append(f"Hasil langkah sebelumnya:\n{prior_outputs}")
        if attempt > 1 and last_error:
            prompt_parts.append(
                f"PERBAIKAN ERROR (percobaan {attempt}/{max_code_retries}):\n"
                f"Kode sebelumnya:\n```python\n{state.get('current_code', '')}\n```\n"
                f"Pesan error:\n{last_error}\n"
                "Perbaiki kode di atas agar tidak error dan tetap menjawab langkah saat ini."
            )

        raw_resp = await invoke_llm(
            [
                SystemMessage(content=CODER_SYSTEM_PROMPT),
                HumanMessage(content="\n\n".join(prompt_parts)),
            ]
        )
        code = extract_python_code(extract_message_text(raw_resp))
        return {"current_code": code}

    async def sandbox_node(state: AgentState) -> dict[str, Any]:
        plan = state["plan"]
        idx = state["current_step_idx"]
        step = plan[idx]
        attempt = state.get("current_attempt", 1)
        code = state.get("current_code", "")

        if ensure_sandbox_ready is not None:
            await ensure_sandbox_ready()

        exec_res = await sandbox.run_code(code, timeout_seconds=timeout_seconds)

        chart_path: str | None = None
        chart_url: str | None = None
        if exec_res.success and exec_res.charts:
            chart_name, chart_bytes = exec_res.charts[0]
            if on_upload_chart is not None:
                try:
                    chart_path, chart_url = await on_upload_chart(
                        step["step_order"], chart_name, chart_bytes
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Gagal mengunggah grafik '%s' langkah %d: %s",
                        chart_name,
                        step["step_order"],
                        exc,
                    )
            else:
                chart_path = chart_name

        status = "success" if exec_res.success else "error"
        output_text = exec_res.stdout if exec_res.success else (exec_res.stderr or exec_res.stdout)

        step_id = await persist_step(
            {
                "step_order": step["step_order"],
                "agent": "coder",
                "code": code,
                "output_text": output_text,
                "chart_path": chart_path,
                "status": status,
                "attempt": attempt,
                "duration_ms": exec_res.duration_ms,
            }
        )

        # Jika gagal dan masih boleh retry, balik ke Coder tanpa memajukan current_step_idx
        if not exec_res.success and attempt < max_code_retries:
            await emit(
                "step_result",
                {
                    "step_id": step_id,
                    "step_order": step["step_order"],
                    "code": code,
                    "output_text": output_text,
                    "chart_url": None,
                    "status": "error",
                    "attempt": attempt,
                    "duration_ms": exec_res.duration_ms,
                },
            )
            return {
                "current_attempt": attempt + 1,
                "last_error": exec_res.stderr or exec_res.stdout or "Eksekusi kode gagal.",
            }

        # Selesai untuk langkah ini (sukses atau sudah mencapai batas percobaan 3x)
        result_record = StepResult(
            step_order=step["step_order"],
            goal=step["goal"],
            code=code,
            stdout=exec_res.stdout,
            stderr=exec_res.stderr,
            chart_path=chart_path,
            chart_url=chart_url,
            status=status,
            attempt=attempt,
            duration_ms=exec_res.duration_ms,
        )

        await emit(
            "step_result",
            {
                "step_id": step_id,
                "step_order": step["step_order"],
                "code": code,
                "output_text": output_text,
                "chart_url": chart_url,
                "status": status,
                "attempt": attempt,
                "duration_ms": exec_res.duration_ms,
            },
        )

        updated_results = [*state.get("step_results", []), result_record]
        return {
            "step_results": updated_results,
            "current_step_idx": idx + 1,
            "current_attempt": 1,
            "last_error": None,
        }

    def route_after_sandbox(state: AgentState) -> str:
        # Masih retry untuk langkah yang sama
        if state.get("last_error") is not None:
            return "coder"
        if state["current_step_idx"] < len(state["plan"]):
            return "coder"
        return "reviewer"

    async def reviewer_node(state: AgentState) -> dict[str, Any]:
        start_ts = time.perf_counter()
        route_mode = state.get("route_mode", "analyze")
        results = state.get("step_results", [])
        mentor_mode = bool(state.get("mentor_mode", False))
        retries = state.get("verification_retries", 0)
        ungrounded = state.get("ungrounded_numbers", [])

        history_block = _format_chat_history(
            state.get("chat_history", []),
            limit=6,
            recent_chars=1200,
            older_chars=500,
        )

        prompt_parts = [
            f"route_mode: {route_mode}",
            f"Dataset aktif: {state.get('dataset_filename', 'dataset.csv')}",
            f"Pertanyaan/pesan pengguna: {state['user_query']}",
            f"mentor_mode: {str(mentor_mode).lower()}",
            f"Riwayat percakapan terakhir:\n{history_block}",
            f"Profil dataset:\n{build_compact_profile(state.get('profile_json', {}))}",
        ]
        if results:
            steps_summary = "\n\n".join(
                f"Langkah {r['step_order']} ({r['status']}, percobaan {r['attempt']}): {r['goal']}\n"
                f"Kode:\n```python\n{r['code']}\n```\n"
                f"Output:\n{r['stdout'] if r['status'] == 'success' else r['stderr']}"
                for r in results
            )
            prompt_parts.append(f"Hasil seluruh langkah eksekusi:\n{steps_summary}")

        if route_mode == "analyze" and retries > 0 and ungrounded:
            prev_draft = (state.get("final_insight") or "").strip()
            draft_section = f"Draf sebelumnya:\n{prev_draft[:2000]}\n\n" if prev_draft else ""
            prompt_parts.append(
                "REVISI WAJIB ANTI-HALUSINASI:\n"
                f"{draft_section}"
                f"Angka berikut di draf sebelumnya TIDAK ditemukan pada output kode sandbox: {', '.join(ungrounded)}.\n"
                "Revisi insight agar HANYA menyebut angka yang benar-benar tertulis di output kode atau profil dataset."
            )

        raw_resp = await invoke_llm(
            [
                SystemMessage(content=REVIEWER_SYSTEM_PROMPT),
                HumanMessage(content="\n\n".join(prompt_parts)),
            ]
        )
        duration_ms = int((time.perf_counter() - start_ts) * 1000)

        text = extract_message_text(raw_resp)
        try:
            parsed = extract_json_object(text)
            raw_insight = parsed.get("insight")
            insight = (
                str(raw_insight).strip()
                if raw_insight is not None and str(raw_insight).strip()
                else text.strip()
            )
            mentor_notes = parsed.get("mentor_notes")
            if not mentor_mode:
                mentor_notes = None
            elif mentor_notes is not None:
                mentor_notes = str(mentor_notes).strip() or None
        except (ValueError, json.JSONDecodeError, KeyError, TypeError):
            insight = text.strip()
            mentor_notes = None

        successful_stdouts = [r["stdout"] for r in results if r["status"] == "success"]

        if route_mode == "chat":
            verified_flag: bool | None = None
            checked_nums: list[str] = []
            ungrounded_nums: list[str] = []
        elif not successful_stdouts:
            # Semua langkah eksekusi gagal: jangan tampilkan badge terverifikasi hijau palsu
            verified_flag = False
            checked_nums = []
            ungrounded_nums = []
        else:
            verification = verify_insight_numbers(
                insight_text=insight,
                step_stdouts=successful_stdouts,
                profile_json=state.get("profile_json"),
                user_query=state["user_query"],
            )
            verified_flag = verification.passed
            checked_nums = verification.checked_numbers
            ungrounded_nums = verification.ungrounded_numbers

            if not verification.passed and retries < 1:
                return {
                    "final_insight": insight,
                    "mentor_notes": mentor_notes,
                    "verification_passed": False,
                    "verification_retries": retries + 1,
                    "needs_reviewer_revision": True,
                    "checked_numbers": checked_nums,
                    "ungrounded_numbers": ungrounded_nums,
                }

        reviewer_payload = {
            "verified": verified_flag,
            "checked_numbers": checked_nums,
            "ungrounded_numbers": ungrounded_nums,
            "mentor_notes": mentor_notes,
        }
        await persist_step(
            {
                "step_order": len(state.get("plan", [])) + 1,
                "agent": "reviewer",
                "code": None,
                "output_text": json.dumps(reviewer_payload, ensure_ascii=False),
                "chart_path": None,
                "status": "success",
                "attempt": retries + 1,
                "duration_ms": duration_ms,
            }
        )

        await emit(
            "reviewer_done",
            {
                "insight": insight,
                "verified": verified_flag,
                "mentor_notes": mentor_notes,
            },
        )

        return {
            "final_insight": insight,
            "mentor_notes": mentor_notes,
            "verification_passed": verified_flag,
            "verification_retries": retries,
            "needs_reviewer_revision": False,
            "checked_numbers": checked_nums,
            "ungrounded_numbers": ungrounded_nums,
        }

    def route_after_reviewer(state: AgentState) -> str:
        if state.get("needs_reviewer_revision", False):
            return "reviewer"
        return END

    graph = StateGraph(AgentState)
    graph.add_node("planner", planner_node)
    graph.add_node("reject_out_of_scope", reject_out_of_scope_node)
    graph.add_node("coder", coder_node)
    graph.add_node("sandbox", sandbox_node)
    graph.add_node("reviewer", reviewer_node)

    graph.add_edge(START, "planner")
    graph.add_conditional_edges(
        "planner",
        route_after_planner,
        {
            "coder": "coder",
            "reviewer": "reviewer",
            "reject_out_of_scope": "reject_out_of_scope",
        },
    )
    graph.add_edge("reject_out_of_scope", END)
    graph.add_edge("coder", "sandbox")
    graph.add_conditional_edges(
        "sandbox",
        route_after_sandbox,
        {"coder": "coder", "reviewer": "reviewer"},
    )
    graph.add_conditional_edges(
        "reviewer",
        route_after_reviewer,
        {"reviewer": "reviewer", END: END},
    )

    return graph.compile()
