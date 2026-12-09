"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Download, FileCode2, FileText, Loader2, X } from "lucide-react";

import { createExport, downloadExportFile } from "@/lib/api";
import type { ExportFormat } from "@/types/api";

interface ExportModalProps {
  sessionId: string;
  sessionTitle: string;
  defaultIncludeMentor: boolean;
  onAuthError?: (err: unknown) => boolean;
  onClose: () => void;
}

export function ExportModal({
  sessionId,
  sessionTitle,
  defaultIncludeMentor,
  onAuthError,
  onClose,
}: ExportModalProps) {
  const [format, setFormat] = useState<ExportFormat>("ipynb");
  const [includeCode, setIncludeCode] = useState(true);
  const [includeCharts, setIncludeCharts] = useState(true);
  const [includeMentor, setIncludeMentor] = useState(defaultIncludeMentor);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !exporting) onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [exporting, onClose]);

  const handleExport = async () => {
    setError(null);
    setExporting(true);
    try {
      const record = await createExport(sessionId, {
        format,
        include_code: includeCode,
        include_charts: includeCharts,
        include_mentor: includeMentor,
      });

      if (!record.download_url && !record.direct_download_url) {
        throw new Error("URL unduhan export tidak tersedia.");
      }

      const safeBase = sessionTitle
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "");
      const fallbackName = `telisik_${safeBase || "analisis"}.${format}`;
      await downloadExportFile(
        record.download_url || "",
        fallbackName,
        record.direct_download_url
      );
      onClose();
    } catch (err) {
      if (onAuthError && onAuthError(err)) {
        return;
      }
      setError(err instanceof Error ? err.message : "Gagal mengekspor hasil analisis.");
    } finally {
      setExporting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="export-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
      onClick={() => !exporting && onClose()}
    >
      <div
        className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h2 id="export-modal-title" className="text-lg font-bold text-slate-950">
            Export hasil analisis
          </h2>
          <button
            type="button"
            disabled={exporting}
            onClick={onClose}
            aria-label="Tutup dialog export"
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* 1. Pilih format sesuai Wireframe 5 */}
        <div className="mt-5">
          <p className="text-xs font-semibold text-slate-700">Pilih format</p>
          <div className="mt-2 grid gap-3 sm:grid-cols-2">
            <button
              type="button"
              onClick={() => setFormat("ipynb")}
              className={`rounded-xl border p-3.5 text-left transition ${
                format === "ipynb"
                  ? "border-slate-900 bg-slate-50 ring-1 ring-slate-900"
                  : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <div className="flex items-center gap-2">
                <span
                  className={`flex h-4 w-4 items-center justify-center rounded-full border ${
                    format === "ipynb" ? "border-slate-900" : "border-slate-400"
                  }`}
                >
                  {format === "ipynb" && <span className="h-2 w-2 rounded-full bg-slate-900" />}
                </span>
                <FileCode2 className="h-4 w-4 text-slate-800" />
                <span className="text-sm font-semibold text-slate-900">Notebook (.ipynb)</span>
              </div>
              <p className="mt-1.5 pl-6 text-xs leading-relaxed text-slate-500">
                Kode + output, bisa dijalankan ulang di Jupyter atau Colab
              </p>
            </button>

            <button
              type="button"
              onClick={() => setFormat("pdf")}
              className={`rounded-xl border p-3.5 text-left transition ${
                format === "pdf"
                  ? "border-slate-900 bg-slate-50 ring-1 ring-slate-900"
                  : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <div className="flex items-center gap-2">
                <span
                  className={`flex h-4 w-4 items-center justify-center rounded-full border ${
                    format === "pdf" ? "border-slate-900" : "border-slate-400"
                  }`}
                >
                  {format === "pdf" && <span className="h-2 w-2 rounded-full bg-slate-900" />}
                </span>
                <FileText className="h-4 w-4 text-slate-800" />
                <span className="text-sm font-semibold text-slate-900">Laporan (PDF)</span>
              </div>
              <p className="mt-1.5 pl-6 text-xs leading-relaxed text-slate-500">
                Ringkasan insight dan grafik, siap dibagikan
              </p>
            </button>
          </div>
        </div>

        {/* 2. Isi yang disertakan (3 checkbox sesuai Wireframe 5) */}
        <div className="mt-5">
          <p className="text-xs font-semibold text-slate-700">Isi yang disertakan</p>
          <div className="mt-2.5 space-y-2.5 text-sm text-slate-700">
            <label className="flex cursor-pointer items-center gap-2.5">
              <input
                type="checkbox"
                checked={includeCode}
                onChange={(e) => setIncludeCode(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 accent-slate-900"
              />
              <span>Kode tiap langkah</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2.5">
              <input
                type="checkbox"
                checked={includeCharts}
                onChange={(e) => setIncludeCharts(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 accent-slate-900"
              />
              <span>Grafik dan tabel</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2.5">
              <input
                type="checkbox"
                checked={includeMentor}
                onChange={(e) => setIncludeMentor(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 accent-slate-900"
              />
              <span>Penjelasan Mode Mentor</span>
            </label>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <span>{error}</span>
          </div>
        )}

        {/* 3. Aksi Batal / Unduh */}
        <div className="mt-6 flex justify-end gap-2.5">
          <button
            type="button"
            disabled={exporting}
            onClick={onClose}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Batal
          </button>
          <button
            type="button"
            disabled={exporting}
            onClick={() => void handleExport()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {exporting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Menyiapkan file...
              </>
            ) : (
              <>
                <Download className="h-3.5 w-3.5" />
                Unduh
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
