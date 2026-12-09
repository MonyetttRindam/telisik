"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BookOpenCheck,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  ImageOff,
  Loader2,
  Maximize2,
  Terminal,
  X,
} from "lucide-react";

import { resolveAssetUrl } from "@/lib/api";
import type { Message, StepStatus } from "@/types/api";

export interface PlanItem {
  step_order: number;
  goal: string;
}

export interface CoderStepView {
  id: string;
  step_order: number;
  code: string;
  output_text: string;
  chart_url: string | null;
  status: StepStatus;
  attempt: number;
  duration_ms: number;
}

export interface ActiveCoderIndicator {
  step_order: number;
  attempt: number;
  status: "writing" | "fixing";
}

export interface AssistantTurnView {
  id: string;
  plannerSteps: PlanItem[];
  coderSteps: CoderStepView[];
  activeCoder: ActiveCoderIndicator | null;
  verified: boolean | null;
  insight: string;
  mentorNotes: string | null;
  errorMessage: string | null;
  isStreaming: boolean;
}

function escapeControlCharsInJsonStrings(input: string): string {
  let out = "";
  let inString = false;
  let escaped = false;
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (inString) {
      if (escaped) {
        out += ch;
        escaped = false;
      } else if (ch === "\\") {
        out += ch;
        escaped = true;
      } else if (ch === '"') {
        out += ch;
        inString = false;
      } else if (ch === "\n") {
        out += "\\n";
      } else if (ch === "\r") {
        // skip CR
      } else if (ch === "\t") {
        out += "\\t";
      } else {
        out += ch;
      }
    } else {
      if (ch === '"') inString = true;
      out += ch;
    }
  }
  return out;
}

function unwrapLegacyJsonContent(
  rawInsight: string,
  existingMentor: string | null
): { insight: string; mentorNotes: string | null } {
  const trimmed = rawInsight.trim();
  if (!trimmed.includes('"insight"')) {
    return { insight: rawInsight, mentorNotes: existingMentor };
  }

  // Lepaskan fence ```json ... ``` jika ada
  const stripped = trimmed
    .replace(/^```(?:json)?\s*/i, "")
    .replace(/\s*```$/i, "")
    .trim();

  // Escape newline mentah HANYA di dalam string JSON agar JSON.parse browser berhasil
  try {
    const start = stripped.indexOf("{");
    const end = stripped.lastIndexOf("}");
    const jsonSlice = start !== -1 && end > start ? stripped.slice(start, end + 1) : stripped;
    const parsed = JSON.parse(escapeControlCharsInJsonStrings(jsonSlice));
    if (parsed && typeof parsed.insight === "string") {
      const mentor =
        existingMentor ||
        (typeof parsed.mentor_notes === "string" && parsed.mentor_notes.trim()
          ? parsed.mentor_notes.trim()
          : null);
      return { insight: parsed.insight.trim(), mentorNotes: mentor };
    }
  } catch {
    // Lanjut ke ekstraksi regex jika JSON terpotong
  }

  const insightMatch = stripped.match(/"insight"\s*:\s*"([\s\S]*?)"\s*(?:,\s*"mentor_notes"|\s*})/);
  if (insightMatch) {
    const insight = insightMatch[1].replace(/\\n/g, "\n").replace(/\\"/g, '"').trim();
    const mentorMatch = stripped.match(/"mentor_notes"\s*:\s*"([\s\S]*?)"\s*}?/);
    const mentor =
      existingMentor ||
      (mentorMatch ? mentorMatch[1].replace(/\\n/g, "\n").replace(/\\"/g, '"').trim() : null);
    return { insight, mentorNotes: mentor };
  }

  return { insight: rawInsight, mentorNotes: existingMentor };
}

/** Mengubah pesan assistant dari database (Message + AgentStep[]) menjadi view-model UI yang seragam. */
export function messageToAssistantTurn(message: Message): AssistantTurnView {
  let plannerSteps: PlanItem[] = [];
  const coderSteps: CoderStepView[] = [];
  let verified: boolean | null = null;
  let mentorNotes: string | null = null;

  for (const step of message.agent_steps) {
    if (step.agent === "planner" && step.output_text) {
      try {
        const parsed = JSON.parse(step.output_text);
        if (Array.isArray(parsed?.steps)) {
          plannerSteps = parsed.steps;
        }
      } catch {
        // Abaikan jika format planner non-JSON
      }
    } else if (step.agent === "coder") {
      coderSteps.push({
        id: step.id,
        step_order: step.step_order,
        code: step.code || "",
        output_text: step.output_text || "",
        chart_url: step.chart_url,
        status: step.status,
        attempt: step.attempt,
        duration_ms: step.duration_ms,
      });
    } else if (step.agent === "reviewer" && step.output_text) {
      try {
        const parsed = JSON.parse(step.output_text);
        if (typeof parsed?.verified === "boolean") {
          verified = parsed.verified;
        }
        if (typeof parsed?.mentor_notes === "string" && parsed.mentor_notes.trim()) {
          mentorNotes = parsed.mentor_notes;
        }
      } catch {
        // Abaikan jika format reviewer non-JSON
      }
    }
  }

  const unwrapped = unwrapLegacyJsonContent(message.content, mentorNotes);

  return {
    id: message.id,
    plannerSteps,
    coderSteps,
    activeCoder: null,
    verified,
    insight: unwrapped.insight,
    mentorNotes: unwrapped.mentorNotes,
    errorMessage: null,
    isStreaming: false,
  };
}

function cleanInlineLatex(text: string): string {
  // Hapus pembungkus LaTeX pendek seperti "$r = -0.9247$" atau "$|r| \ge 0.7$"
  // tanpa menyentuh harga mata uang seperti "$100".
  return text
    .replace(/\$\$([^$]+)\$\$/g, (_, inner: string) => inner.trim())
    .replace(/\$([^$\n]{1,60})\$/g, (full: string, inner: string) => {
      if (/[=<>\\^_|]/.test(inner)) {
        return inner
          .replace(/\\ge(?:q)?/g, "≥")
          .replace(/\\le(?:q)?/g, "≤")
          .replace(/\\pm/g, "±")
          .replace(/\\times/g, "×")
          .replace(/\\approx/g, "≈")
          .trim();
      }
      return full;
    });
}

function renderInlineMarkdown(text: string) {
  const cleaned = cleanInlineLatex(text);
  const parts = cleaned.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|\*[^*\n]+\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-slate-950">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={i}
          className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[12px] text-slate-800"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return (
        <em key={i} className="italic">
          {part.slice(1, -1)}
        </em>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

function isTableRow(line: string): boolean {
  const s = line.trim();
  return s.startsWith("|") && s.endsWith("|") && s.split("|").length >= 3;
}

function isTableSeparator(line: string): boolean {
  const cells = line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((c) => c.trim());
  return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

function parseTableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((c) => c.trim());
}

function MarkdownBlock({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let idx = 0;

  while (idx < lines.length) {
    const rawLine = lines[idx];
    const line = rawLine.trim();

    if (!line) {
      blocks.push(<div key={`sp-${idx}`} className="h-1" />);
      idx += 1;
      continue;
    }

    // Fenced code block
    if (line.startsWith("```")) {
      const codeLines: string[] = [];
      const startIdx = idx;
      idx += 1;
      while (idx < lines.length && !lines[idx].trim().startsWith("```")) {
        codeLines.push(lines[idx]);
        idx += 1;
      }
      if (idx < lines.length) idx += 1;
      blocks.push(
        <pre
          key={`code-${startIdx}`}
          className="overflow-x-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-100"
        >
          <code>{codeLines.join("\n")}</code>
        </pre>
      );
      continue;
    }

    // Markdown table
    if (isTableRow(line) && idx + 1 < lines.length && isTableSeparator(lines[idx + 1])) {
      const startIdx = idx;
      const headers = parseTableCells(line);
      const rows: string[][] = [];
      idx += 2;
      while (idx < lines.length && isTableRow(lines[idx])) {
        rows.push(parseTableCells(lines[idx]));
        idx += 1;
      }
      blocks.push(
        <div key={`tbl-${startIdx}`} className="my-2 overflow-x-auto rounded-lg border border-slate-200">
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-slate-50 text-slate-700">
              <tr>
                {headers.map((cell, ci) => (
                  <th key={ci} className="border-b border-slate-200 px-3 py-2 font-semibold">
                    {renderInlineMarkdown(cell)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((row, ri) => (
                <tr key={ri} className="hover:bg-slate-50/70">
                  {headers.map((_, ci) => (
                    <td key={ci} className="px-3 py-2 text-slate-700">
                      {renderInlineMarkdown(row[ci] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (line.startsWith("#### ")) {
      blocks.push(
        <h5 key={`h4-${idx}`} className="pt-1 text-xs font-bold text-slate-900">
          {renderInlineMarkdown(line.slice(5))}
        </h5>
      );
    } else if (line.startsWith("### ")) {
      blocks.push(
        <h4 key={`h3-${idx}`} className="pt-1 text-sm font-bold text-slate-950">
          {renderInlineMarkdown(line.slice(4))}
        </h4>
      );
    } else if (line.startsWith("## ")) {
      blocks.push(
        <h3 key={`h2-${idx}`} className="pt-1 text-base font-bold text-slate-950">
          {renderInlineMarkdown(line.slice(3))}
        </h3>
      );
    } else if (line.startsWith("# ")) {
      blocks.push(
        <h3 key={`h1-${idx}`} className="pt-1 text-base font-bold text-slate-950">
          {renderInlineMarkdown(line.slice(2))}
        </h3>
      );
    } else if (line.startsWith("> ")) {
      blocks.push(
        <blockquote
          key={`bq-${idx}`}
          className="border-l-2 border-slate-300 pl-3 text-slate-600 italic"
        >
          {renderInlineMarkdown(line.slice(2))}
        </blockquote>
      );
    } else if (line.startsWith("- ") || line.startsWith("* ")) {
      blocks.push(
        <div key={`ul-${idx}`} className="flex gap-2 pl-1">
          <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-slate-400" />
          <p className="flex-1">{renderInlineMarkdown(line.slice(2))}</p>
        </div>
      );
    } else if (/^\d+[.)]\s+/.test(line)) {
      const m = line.match(/^(\d+[.)])\s+(.*)$/);
      blocks.push(
        <div key={`ol-${idx}`} className="flex gap-2 pl-1">
          <span className="shrink-0 font-semibold text-slate-600">{m?.[1]}</span>
          <p className="flex-1">{renderInlineMarkdown(m?.[2] ?? line)}</p>
        </div>
      );
    } else {
      blocks.push(<p key={`p-${idx}`}>{renderInlineMarkdown(line)}</p>);
    }

    idx += 1;
  }

  return <div className="space-y-1.5 text-sm leading-relaxed text-slate-800">{blocks}</div>;
}

export function AssistantTurnCard({ turn }: { turn: AssistantTurnView }) {
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const [brokenCharts, setBrokenCharts] = useState<Record<string, boolean>>({});
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!lightboxUrl) return;
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxUrl(null);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [lightboxUrl]);

  const toggleStep = (id: string) => {
    setExpandedSteps((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const handleCopy = async (id: string, code: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedId(id);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopiedId(null), 1600);
    } catch {
      // Abaikan jika clipboard diblokir browser
    }
  };

  return (
    <div className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
      {/* 1. Planner */}
      {turn.plannerSteps.length > 0 ? (
        <div className="flex flex-wrap items-start gap-2.5 text-xs">
          <span className="shrink-0 rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-800">
            Planner
          </span>
          <div className="flex-1 leading-relaxed text-slate-700">
            {turn.plannerSteps.map((s) => (
              <span key={s.step_order} className="mr-3 inline-block">
                <strong className="text-slate-900">{s.step_order})</strong> {s.goal}
              </span>
            ))}
          </div>
        </div>
      ) : (
        turn.isStreaming && (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-700" />
            <span>Planner sedang menyusun rencana langkah analisis...</span>
          </div>
        )
      )}

      {/* 2. Coder + Sandbox Steps */}
      {turn.coderSteps.map((step) => {
        const isOpen = !!expandedSteps[step.id];
        const firstLine =
          step.code
            .split("\n")
            .find((l) => l.trim() && !l.trim().startsWith("import ") && !l.trim().startsWith("from ")) ||
          step.code.split("\n")[0] ||
          "";
        const resolvedChart = resolveAssetUrl(step.chart_url);
        const secondsLabel = (step.duration_ms / 1000).toFixed(1).replace(".", ",");

        return (
          <div key={step.id} className="space-y-2">
            <div className="flex items-start gap-2.5">
              <span className="mt-0.5 shrink-0 rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-800">
                Coder
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                  <code className="truncate text-xs text-slate-800">{firstLine}</code>
                  <button
                    type="button"
                    onClick={() => toggleStep(step.id)}
                    className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-950"
                  >
                    {isOpen ? (
                      <>
                        Tutup kode <ChevronUp className="h-3.5 w-3.5" />
                      </>
                    ) : (
                      <>
                        Lihat kode lengkap <ChevronDown className="h-3.5 w-3.5" />
                      </>
                    )}
                  </button>
                </div>

                <div className="mt-1 flex flex-wrap items-center gap-x-2 text-[11px] text-slate-500">
                  <span>
                    Langkah {step.step_order}
                    {step.attempt > 1 ? ` · percobaan ${step.attempt}` : ""}
                  </span>
                  <span>·</span>
                  <span>Dijalankan di sandbox · {secondsLabel} detik</span>
                  {step.status === "error" && (
                    <span className="rounded bg-rose-50 px-1.5 py-0.5 font-medium text-rose-700">
                      {step.attempt >= 3 ? "Gagal setelah 3 percobaan" : "Error — mencoba perbaikan otomatis"}
                    </span>
                  )}
                </div>

                {isOpen && (
                  <div className="mt-2 overflow-hidden rounded-xl border border-slate-200 bg-slate-950 text-slate-100">
                    <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 text-[11px] text-slate-400">
                      <span className="inline-flex items-center gap-1.5 font-mono">
                        <Terminal className="h-3 w-3" />
                        Python (Sandbox)
                      </span>
                      <button
                        type="button"
                        onClick={() => void handleCopy(step.id, step.code)}
                        className="inline-flex items-center gap-1 rounded px-2 py-0.5 hover:bg-slate-800 hover:text-white"
                      >
                        {copiedId === step.id ? (
                          <>
                            <Check className="h-3 w-3 text-emerald-400" />
                            Disalin
                          </>
                        ) : (
                          <>
                            <Copy className="h-3 w-3" />
                            Salin
                          </>
                        )}
                      </button>
                    </div>
                    <pre className="max-h-72 overflow-auto p-3 text-xs leading-relaxed">
                      <code>{step.code}</code>
                    </pre>
                    {step.output_text && (
                      <div className="border-t border-slate-800 bg-slate-900/80 p-3">
                        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                          Output {step.status === "error" ? "(stderr)" : "(stdout)"}
                        </p>
                        <pre
                          className={`max-h-48 overflow-auto whitespace-pre-wrap text-[11px] ${
                            step.status === "error" ? "text-rose-300" : "text-emerald-200"
                          }`}
                        >
                          {step.output_text}
                        </pre>
                      </div>
                    )}
                  </div>
                )}

                {resolvedChart && (
                  <div className="group relative mt-3 overflow-hidden rounded-xl border border-slate-200 bg-white p-2">
                    {brokenCharts[step.id] ? (
                      <div className="flex flex-col items-center justify-center gap-1.5 py-8 text-xs text-slate-500">
                        <ImageOff className="h-5 w-5 text-slate-400" />
                        <span>Pratinjau grafik kedaluwarsa atau gagal dimuat.</span>
                        <button
                          type="button"
                          onClick={() => window.location.reload()}
                          className="font-semibold text-slate-800 underline underline-offset-2"
                        >
                          Muat ulang halaman
                        </button>
                      </div>
                    ) : (
                      <>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={resolvedChart}
                          alt={`Grafik langkah ${step.step_order}`}
                          onClick={() => setLightboxUrl(resolvedChart)}
                          onError={() =>
                            setBrokenCharts((prev) => ({ ...prev, [step.id]: true }))
                          }
                          className="mx-auto max-h-96 w-auto cursor-zoom-in rounded-lg object-contain"
                        />
                        <button
                          type="button"
                          onClick={() => setLightboxUrl(resolvedChart)}
                          className="absolute top-3 right-3 inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white/90 px-2.5 py-1 text-[11px] font-medium text-slate-700 opacity-0 shadow-xs transition group-hover:opacity-100 hover:bg-white"
                        >
                          <Maximize2 className="h-3 w-3" />
                          Perbesar
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })}

      {/* Indikator live saat Coder/Sandbox sedang bekerja */}
      {turn.activeCoder && (
        <div className="flex items-center gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-800" />
          <span>
            {turn.activeCoder.status === "fixing"
              ? `Coder memperbaiki kode langkah ${turn.activeCoder.step_order} (percobaan ${turn.activeCoder.attempt}/3)...`
              : `Coder menulis & menjalankan kode langkah ${turn.activeCoder.step_order} di sandbox...`}
          </span>
        </div>
      )}

      {/* 3. Reviewer verification badge (hanya tampil jika ada langkah kode yang dijalankan) */}
      {turn.verified !== null && turn.coderSteps.length > 0 && (
        <div className="flex items-center gap-2 pt-1 text-xs">
          <span className="rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 font-semibold text-slate-800">
            Reviewer
          </span>
          {turn.verified && turn.coderSteps.some((s) => s.status === "success") ? (
            <span className="inline-flex items-center gap-1 font-medium text-emerald-700">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Angka di insight cocok dengan hasil kode
            </span>
          ) : !turn.coderSteps.some((s) => s.status === "success") ? (
            <span className="inline-flex items-center gap-1 font-medium text-rose-700">
              <AlertTriangle className="h-3.5 w-3.5" />
              Eksekusi kode gagal — jawaban dirangkum dari profil data
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 font-medium text-amber-700">
              <AlertTriangle className="h-3.5 w-3.5" />
              Sebagian angka berbeda tipis — cek output kode untuk detail presisi
            </span>
          )}
        </div>
      )}

      {/* 4. Insight utama */}
      {turn.insight && (
        <div className="flex items-start gap-2.5">
          <span className="mt-0.5 shrink-0 rounded-full bg-slate-900 px-2.5 py-0.5 text-xs font-semibold text-white">
            Insight
          </span>
          <div className="min-w-0 flex-1">
            <MarkdownBlock text={turn.insight} />
          </div>
        </div>
      )}

      {/* 5. Blok Mode Mentor (Wireframe 4 item #5) */}
      {turn.mentorNotes && (
        <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4">
          <div className="flex items-center gap-2 text-xs font-bold text-amber-900">
            <BookOpenCheck className="h-4 w-4 text-amber-700" />
            Mode Mentor — Kenapa langkah ini dipakai?
          </div>
          <div className="mt-2 text-xs leading-relaxed text-amber-950/90">
            <MarkdownBlock text={turn.mentorNotes} />
          </div>
        </div>
      )}

      {/* Error fatal jika stream gagal */}
      {turn.errorMessage && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
          {turn.errorMessage}
        </div>
      )}

      {/* Lightbox grafik */}
      {lightboxUrl && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Pratinjau grafik ukuran penuh"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-6"
          onClick={() => setLightboxUrl(null)}
        >
          <button
            type="button"
            aria-label="Tutup pratinjau grafik"
            onClick={() => setLightboxUrl(null)}
            className="absolute top-5 right-5 rounded-full bg-white/15 p-2 text-white hover:bg-white/25"
          >
            <X className="h-5 w-5" />
          </button>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={lightboxUrl}
            alt="Grafik ukuran penuh"
            className="max-h-[90vh] max-w-[92vw] rounded-xl bg-white p-2 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  );
}
