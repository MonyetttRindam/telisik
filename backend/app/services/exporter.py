import asyncio
import base64
import io
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from xml.sax.saxutils import escape as xml_escape

import nbformat
from nbformat.v4 import new_code_cell, new_markdown_cell, new_notebook, new_output
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image as RLImage,
)
from reportlab.platypus import (
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.agents.graph import extract_json_object
from app.models.agent_step import AgentStep
from app.models.dataset import Dataset
from app.models.enums import AgentName, MessageRole, StepStatus
from app.models.message import Message
from app.models.session import AnalysisSession
from app.sandbox.base import build_loader_helper_code

ChartLoader = Callable[[str], Awaitable[bytes | None]]
_INLINE_MD_TOKEN_RE = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)")


@dataclass(slots=True)
class ExportOptions:
    include_code: bool = True
    include_charts: bool = True
    include_mentor: bool = False


@dataclass(slots=True)
class TurnBundle:
    question: str
    insight: str
    planner_steps: list[dict] = field(default_factory=list)
    coder_steps: list[AgentStep] = field(default_factory=list)
    verified: bool | None = None
    mentor_notes: str | None = None


def slugify_filename(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return (slug[:60] or "sesi_telisik")


def _extract_turns(messages: list[Message]) -> list[TurnBundle]:
    """Pasangkan setiap pertanyaan user dengan jawaban assistant + langkah suksesnya."""
    turns: list[TurnBundle] = []
    pending_question: str | None = None

    for msg in messages:
        if msg.role == MessageRole.USER:
            pending_question = msg.content.strip()
            continue

        if msg.role == MessageRole.ASSISTANT:
            planner_steps: list[dict] = []
            successful_coders: dict[int, AgentStep] = {}
            verified: bool | None = None
            mentor_notes: str | None = None

            for step in msg.agent_steps:
                if step.agent == AgentName.PLANNER and step.output_text:
                    try:
                        parsed = json.loads(step.output_text)
                        if isinstance(parsed.get("steps"), list):
                            planner_steps = parsed["steps"]
                    except (ValueError, json.JSONDecodeError):
                        pass
                elif step.agent == AgentName.CODER and step.status == StepStatus.SUCCESS:
                    successful_coders[step.step_order] = step
                elif step.agent == AgentName.REVIEWER and step.output_text:
                    try:
                        parsed = json.loads(step.output_text)
                        if isinstance(parsed.get("verified"), bool):
                            verified = parsed["verified"]
                        notes = parsed.get("mentor_notes")
                        if isinstance(notes, str) and notes.strip():
                            mentor_notes = notes.strip()
                    except (ValueError, json.JSONDecodeError):
                        pass

            ordered_coders = [successful_coders[k] for k in sorted(successful_coders.keys())]
            insight_text = msg.content.strip()
            if '"insight"' in insight_text:
                try:
                    unwrapped = extract_json_object(insight_text)
                    if isinstance(unwrapped.get("insight"), str):
                        insight_text = unwrapped["insight"].strip()
                    if not mentor_notes and isinstance(unwrapped.get("mentor_notes"), str):
                        mentor_notes = unwrapped["mentor_notes"].strip() or None
                except ValueError:
                    pass

            turns.append(
                TurnBundle(
                    question=pending_question or "Analisis Dataset",
                    insight=insight_text,
                    planner_steps=planner_steps,
                    coder_steps=ordered_coders,
                    verified=verified,
                    mentor_notes=mentor_notes,
                )
            )
            pending_question = None

    return turns


async def generate_ipynb_bytes(
    *,
    session: AnalysisSession,
    dataset: Dataset | None,
    messages: list[Message],
    load_chart: ChartLoader,
    options: ExportOptions,
) -> bytes:
    """Bangun Jupyter Notebook (.ipynb v4) yang valid dan dapat dijalankan ulang."""
    nb = new_notebook(
        metadata={
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": "3.12"},
        }
    )

    exported_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    header_lines = [
        f"# {session.title}",
        "",
        f"Diekspor oleh **Telisik — AI Data Analyst Agent** pada `{exported_at}`.",
    ]
    if dataset is not None:
        header_lines.append("")
        header_lines.append(
            f"- **Dataset:** `{dataset.filename}` "
            f"({dataset.row_count:,} baris × {dataset.column_count} kolom)"
        )
        summary = (dataset.profile_json or {}).get("summary", {})
        if summary:
            header_lines.append(
                f"- **Profil otomatis:** Missing value `{summary.get('missing_columns_count', 0)}` kolom · "
                f"Outlier `{summary.get('outlier_rows_count', 0)}` baris · "
                f"Duplikat `{summary.get('duplicate_rows_count', 0)}` · "
                f"Korelasi kuat `{summary.get('strong_correlations_count', 0)}` pasang"
            )
    nb.cells.append(new_markdown_cell("\n".join(header_lines)))

    # Cell setup reproducible untuk Jupyter / Google Colab (identik dengan preamble sandbox)
    if options.include_code:
        filename = dataset.filename if dataset else "dataset.csv"
        loader_code = build_loader_helper_code()
        setup_code = (
            "import os\n"
            "import pandas as pd\n"
            "import numpy as np\n"
            "import matplotlib.pyplot as plt\n"
            "import seaborn as sns\n\n"
            f"DATA_PATH = os.environ.get('TELISIK_DATA_PATH', {filename!r})\n"
            "os.environ['TELISIK_DATA_PATH'] = DATA_PATH\n\n"
            f"{loader_code}\n"
            "df = load_telisik_df(DATA_PATH)\n"
            'print(f"Dataset dimuat: {df.shape[0]} baris x {df.shape[1]} kolom")\n'
            "df.head()"
        )
        nb.cells.append(new_code_cell(setup_code))

    turns = _extract_turns(messages)
    for idx, turn in enumerate(turns, start=1):
        md_parts = [f"## Pertanyaan {idx}: {turn.question}"]
        if turn.planner_steps:
            md_parts.append("")
            md_parts.append("**Rencana Analisis (Planner):**")
            for step in turn.planner_steps:
                md_parts.append(f"{step.get('step_order', '')}. {step.get('goal', '')}")
        nb.cells.append(new_markdown_cell("\n".join(md_parts)))

        for step in turn.coder_steps:
            chart_bytes: bytes | None = None
            if options.include_charts and step.chart_path:
                chart_bytes = await load_chart(step.chart_path)

            if options.include_code and step.code:
                outputs = []
                if step.output_text:
                    outputs.append(
                        new_output(
                            output_type="stream",
                            name="stdout",
                            text=step.output_text + "\n",
                        )
                    )
                if chart_bytes:
                    b64_png = base64.b64encode(chart_bytes).decode("ascii")
                    outputs.append(
                        new_output(
                            output_type="display_data",
                            data={"image/png": b64_png, "text/plain": ["<Grafik Telisik>"]},
                        )
                    )
                nb.cells.append(
                    new_code_cell(
                        source=step.code,
                        execution_count=step.step_order,
                        outputs=outputs,
                    )
                )
            elif chart_bytes:
                b64_png = base64.b64encode(chart_bytes).decode("ascii")
                nb.cells.append(
                    new_markdown_cell(
                        f"![Grafik Langkah {step.step_order}](data:image/png;base64,{b64_png})"
                    )
                )

        insight_lines = ["### Insight (Reviewer)"]
        if turn.verified is True:
            insight_lines.append("> ✓ Angka pada insight terverifikasi cocok dengan hasil kode.")
            insight_lines.append("")
        insight_lines.append(turn.insight or "_Tidak ada ringkasan insight._")
        nb.cells.append(new_markdown_cell("\n".join(insight_lines)))

        if options.include_mentor and turn.mentor_notes:
            mentor_md = f"### Mode Mentor — Alasan Langkah Analisis\n\n> {turn.mentor_notes}"
            nb.cells.append(new_markdown_cell(mentor_md))

    nbformat.validate(nb)
    return nbformat.writes(nb).encode("utf-8")


def _clean_inline_latex(text: str) -> str:
    """Bersihkan pembungkus LaTeX pendek seperti '$r = -0.92$' menjadi teks biasa."""
    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1)
        if re.search(r"[=<>\\^_|]", inner):
            return (
                inner.replace(r"\geq", ">=")
                .replace(r"\ge", ">=")
                .replace(r"\leq", "<=")
                .replace(r"\le", "<=")
                .replace(r"\pm", "+/-")
                .replace(r"\times", "x")
                .strip()
            )
        return match.group(0)

    text = re.sub(r"\$\$([^$]+)\$\$", lambda m: m.group(1).strip(), text)
    return re.sub(r"\$([^$\n]{1,60})\$", _replace, text)


def _md_to_rl_html(text: str) -> str:
    """Tokenisasi **bold**, *italic*, dan `code` satu-pass menjadi markup XML aman ReportLab."""
    cleaned = _clean_inline_latex(text)
    parts: list[str] = []
    last_end = 0
    for match in _INLINE_MD_TOKEN_RE.finditer(cleaned):
        if match.start() > last_end:
            parts.append(xml_escape(cleaned[last_end : match.start()]))
        token = match.group(0)
        if token.startswith("`") and token.endswith("`"):
            parts.append(f'<font face="Courier">{xml_escape(token[1:-1])}</font>')
        elif token.startswith("**") and token.endswith("**"):
            parts.append(f"<b>{xml_escape(token[2:-2])}</b>")
        elif token.startswith("*") and token.endswith("*"):
            parts.append(f"<i>{xml_escape(token[1:-1])}</i>")
        else:
            parts.append(xml_escape(token))
        last_end = match.end()
    if last_end < len(cleaned):
        parts.append(xml_escape(cleaned[last_end:]))
    return "".join(parts)


def _safe_paragraph(markup: str, style: ParagraphStyle, fallback_plain: str | None = None) -> Paragraph:
    try:
        return Paragraph(markup, style)
    except Exception:  # noqa: BLE001
        return Paragraph(xml_escape(fallback_plain or markup), style)


def _is_md_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _is_md_table_separator(line: str) -> bool:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c) is not None for c in cells)


def _parse_md_table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _draw_page_footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawString(2 * cm, 1.3 * cm, "Telisik — Laporan Exploratory Data Analysis")
    canvas.drawRightString(A4[0] - 2 * cm, 1.3 * cm, f"Halaman {doc.page}")
    canvas.restoreState()


def _build_pdf_document_sync(
    *,
    session_title: str,
    dataset: Dataset | None,
    turns: list[TurnBundle],
    chart_bytes_map: dict[str, bytes],
    options: ExportOptions,
) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2.2 * cm,
        title=session_title,
        author="Telisik AI Data Analyst",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TelisikTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "TelisikSubtitle",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    h2_style = ParagraphStyle(
        "TelisikH2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "TelisikBody",
        parent=styles["Normal"],
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=5,
    )
    meta_label_style = ParagraphStyle(
        "TelisikMetaLabel",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#1e293b"),
    )
    meta_val_style = ParagraphStyle(
        "TelisikMetaVal",
        parent=styles["Normal"],
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#1e293b"),
    )
    badge_ok_style = ParagraphStyle(
        "TelisikBadgeOk",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.5,
        textColor=colors.HexColor("#047857"),
        spaceAfter=6,
    )
    code_style = ParagraphStyle(
        "TelisikCode",
        parent=styles["Code"],
        fontName="Courier",
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#0f172a"),
        backColor=colors.HexColor("#f1f5f9"),
        borderPadding=6,
    )
    mentor_style = ParagraphStyle(
        "TelisikMentor",
        parent=styles["Normal"],
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#78350f"),
    )

    story: list = []
    exported_at = datetime.now(UTC).strftime("%d %b %Y · %H:%M UTC")
    story.append(_safe_paragraph(xml_escape(session_title), title_style, session_title))
    story.append(
        Paragraph(f"Laporan Analisis Otomatis Telisik · Diekspor {exported_at}", subtitle_style)
    )

    # Ringkasan Dataset + Profil Otomatis (pakai Paragraph agar wrapping rapi & escape benar)
    if dataset is not None:
        summary = (dataset.profile_json or {}).get("summary", {})
        meta_rows = [
            [
                Paragraph("Dataset", meta_label_style),
                _safe_paragraph(xml_escape(dataset.filename), meta_val_style, dataset.filename),
                Paragraph("Dimensi", meta_label_style),
                Paragraph(
                    f"{dataset.row_count:,} baris × {dataset.column_count} kolom",
                    meta_val_style,
                ),
            ],
            [
                Paragraph("Missing value", meta_label_style),
                Paragraph(f"{summary.get('missing_columns_count', 0)} kolom", meta_val_style),
                Paragraph("Outlier (IQR)", meta_label_style),
                Paragraph(f"{summary.get('outlier_rows_count', 0):,} baris", meta_val_style),
            ],
            [
                Paragraph("Duplikat", meta_label_style),
                Paragraph(f"{summary.get('duplicate_rows_count', 0):,} baris", meta_val_style),
                Paragraph("Korelasi kuat", meta_label_style),
                Paragraph(f"{summary.get('strong_correlations_count', 0)} pasang", meta_val_style),
            ],
        ]
        meta_table = Table(meta_rows, colWidths=[3 * cm, 5.5 * cm, 3 * cm, 5.5 * cm])
        meta_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f8fafc")),
                    ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f8fafc")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(meta_table)
        story.append(Spacer(1, 0.5 * cm))

    max_img_width = 16.5 * cm
    max_img_height = 10.5 * cm

    if not turns:
        story.append(Paragraph("Belum ada riwayat pertanyaan analisis pada sesi ini.", body_style))

    for idx, turn in enumerate(turns, start=1):
        story.append(_safe_paragraph(f"{idx}. {xml_escape(turn.question)}", h2_style, turn.question))

        if turn.planner_steps:
            plan_text = " · ".join(
                f"<b>{s.get('step_order', '')})</b> {xml_escape(str(s.get('goal', '')))}"
                for s in turn.planner_steps
            )
            story.append(_safe_paragraph(f"<b>Rencana Planner:</b> {plan_text}", body_style))

        for step in turn.coder_steps:
            if options.include_code and step.code:
                story.append(
                    Paragraph(
                        f"<b>Kode Langkah {step.step_order}</b> (sandbox {step.duration_ms / 1000:.1f} detik):",
                        body_style,
                    )
                )
                clipped_code = step.code[:3500]
                story.append(Preformatted(clipped_code, code_style, maxLineLength=92))
                story.append(Spacer(1, 0.2 * cm))

            if options.include_charts and step.chart_path:
                chart_bytes = chart_bytes_map.get(step.chart_path)
                if chart_bytes:
                    try:
                        with PILImage.open(io.BytesIO(chart_bytes)) as pil_img:
                            w_px, h_px = pil_img.size
                        ratio = min(max_img_width / max(w_px, 1), max_img_height / max(h_px, 1))
                        img_w = w_px * ratio
                        img_h = h_px * ratio
                        story.append(
                            RLImage(io.BytesIO(chart_bytes), width=img_w, height=img_h)
                        )
                        story.append(Spacer(1, 0.3 * cm))
                    except Exception:  # noqa: BLE001
                        story.append(
                            Paragraph(
                                f"<i>[Grafik langkah {step.step_order} tidak dapat dirender]</i>",
                                body_style,
                            )
                        )

        if turn.verified is True:
            story.append(
                Paragraph(
                    "[Terverifikasi Reviewer] Angka cocok dengan hasil eksekusi kode",
                    badge_ok_style,
                )
            )

        insight_lines = (turn.insight or "").splitlines()
        line_idx = 0
        while line_idx < len(insight_lines):
            clean = insight_lines[line_idx].strip()
            if not clean:
                line_idx += 1
                continue

            # Render tabel Markdown menjadi ReportLab Table rapi
            if (
                _is_md_table_row(clean)
                and line_idx + 1 < len(insight_lines)
                and _is_md_table_separator(insight_lines[line_idx + 1])
            ):
                header_cells = _parse_md_table_cells(clean)
                col_count = max(len(header_cells), 1)
                table_data = [
                    [_safe_paragraph(f"<b>{_md_to_rl_html(c)}</b>", meta_val_style, c) for c in header_cells]
                ]
                line_idx += 2
                while line_idx < len(insight_lines) and _is_md_table_row(insight_lines[line_idx]):
                    row_cells = _parse_md_table_cells(insight_lines[line_idx])
                    padded = (row_cells + [""] * col_count)[:col_count]
                    table_data.append([_safe_paragraph(_md_to_rl_html(c), meta_val_style, c) for c in padded])
                    line_idx += 1
                col_width = (17.0 / col_count) * cm
                md_table = Table(table_data, colWidths=[col_width] * col_count, repeatRows=1)
                md_table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("PADDING", (0, 0), (-1, -1), 5),
                        ]
                    )
                )
                story.append(Spacer(1, 0.15 * cm))
                story.append(md_table)
                story.append(Spacer(1, 0.25 * cm))
                continue

            if clean.startswith(("- ", "* ")):
                story.append(_safe_paragraph(f"• {_md_to_rl_html(clean[2:])}", body_style, clean))
            elif clean.startswith("#### "):
                story.append(_safe_paragraph(f"<b>{_md_to_rl_html(clean[5:])}</b>", body_style, clean))
            elif clean.startswith("### "):
                story.append(_safe_paragraph(f"<b>{_md_to_rl_html(clean[4:])}</b>", body_style, clean))
            elif clean.startswith("## "):
                story.append(_safe_paragraph(f"<b>{_md_to_rl_html(clean[3:])}</b>", body_style, clean))
            else:
                story.append(_safe_paragraph(_md_to_rl_html(clean), body_style, clean))
            line_idx += 1

        if options.include_mentor and turn.mentor_notes:
            # Multi-row Table agar blok Mode Mentor bisa terbelah lintas halaman tanpa LayoutError
            mentor_rows = [
                [Paragraph("<b>Mode Mentor — Alasan Langkah Analisis:</b>", mentor_style)]
            ]
            for raw_note_line in turn.mentor_notes.splitlines():
                note_line = raw_note_line.strip()
                if not note_line:
                    continue
                # Pecah baris sangat panjang menjadi potongan aman agar satu row tidak melebihi 1 halaman
                for chunk_start in range(0, len(note_line), 900):
                    chunk = note_line[chunk_start : chunk_start + 900]
                    mentor_rows.append([_safe_paragraph(_md_to_rl_html(chunk), mentor_style, chunk)])
            mentor_box = Table(mentor_rows, colWidths=[17 * cm])
            mentor_box.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fffbeb")),
                        ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#fcd34d")),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story.append(Spacer(1, 0.2 * cm))
            story.append(mentor_box)

        story.append(Spacer(1, 0.4 * cm))

    doc.build(story, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
    return buffer.getvalue()


async def generate_pdf_bytes(
    *,
    session: AnalysisSession,
    dataset: Dataset | None,
    messages: list[Message],
    load_chart: ChartLoader,
    options: ExportOptions,
) -> bytes:
    """Bangun laporan PDF rapi (A4) memakai ReportLab secara non-blocking di worker thread."""
    turns = _extract_turns(messages)
    chart_bytes_map: dict[str, bytes] = {}
    if options.include_charts:
        unique_paths = list(
            dict.fromkeys(
                step.chart_path
                for turn in turns
                for step in turn.coder_steps
                if step.chart_path
            )
        )
        for path in unique_paths:
            raw = await load_chart(path)
            if raw:
                chart_bytes_map[path] = raw

    return await asyncio.to_thread(
        _build_pdf_document_sync,
        session_title=session.title,
        dataset=dataset,
        turns=turns,
        chart_bytes_map=chart_bytes_map,
        options=options,
    )
