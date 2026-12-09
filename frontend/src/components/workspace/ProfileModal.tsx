"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";

import { formatNumberId } from "@/lib/api";
import type { Dataset } from "@/types/api";

type TabKey = "columns" | "correlations" | "sample";

interface ProfileModalProps {
  dataset: Dataset;
  onClose: () => void;
}

export function ProfileModal({ dataset, onClose }: ProfileModalProps) {
  const [tab, setTab] = useState<TabKey>("columns");
  const profile = dataset.profile_json;

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose]);

  if (!profile) return null;

  const sampleColumns =
    profile.sample_rows.length > 0 ? Object.keys(profile.sample_rows[0]) : [];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="profile-modal-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <h2 id="profile-modal-title" className="text-lg font-bold text-slate-950">
              Profil lengkap dataset
            </h2>
            <p className="mt-0.5 font-mono text-xs text-slate-500">
              {dataset.filename} · {formatNumberId(dataset.row_count)} baris ·{" "}
              {formatNumberId(dataset.column_count)} kolom
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup modal profil"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Ringkasan 4 metrik */}
        <div className="grid grid-cols-2 gap-3 border-b border-slate-100 bg-slate-50 px-6 py-3 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
            <p className="text-[11px] text-slate-500">Missing value</p>
            <p className="text-sm font-bold text-slate-900">
              {profile.summary.missing_columns_count} kolom
            </p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
            <p className="text-[11px] text-slate-500">Outlier (IQR)</p>
            <p className="text-sm font-bold text-slate-900">
              {formatNumberId(profile.summary.outlier_rows_count)} baris
            </p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
            <p className="text-[11px] text-slate-500">Duplikat</p>
            <p className="text-sm font-bold text-slate-900">
              {formatNumberId(profile.summary.duplicate_rows_count)} baris
            </p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2">
            <p className="text-[11px] text-slate-500">Korelasi kuat (|r| ≥ 0.7)</p>
            <p className="text-sm font-bold text-slate-900">
              {profile.summary.strong_correlations_count} pasang
            </p>
          </div>
        </div>

        {/* Tab navigasi */}
        <div className="flex gap-2 border-b border-slate-200 px-6 pt-3 text-xs font-semibold">
          {(
            [
              ["columns", `Statistik kolom (${profile.columns.length})`],
              ["correlations", `Korelasi kuat (${profile.strong_correlations.length})`],
              ["sample", `Pratinjau data (${profile.sample_rows.length} baris)`],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              className={`border-b-2 px-3 py-2 transition ${
                tab === key
                  ? "border-slate-900 text-slate-900"
                  : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-auto p-6">
          {tab === "columns" && (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-2 pr-4 font-semibold">Kolom</th>
                    <th className="py-2 pr-4 font-semibold">Tipe</th>
                    <th className="py-2 pr-4 font-semibold">Missing</th>
                    <th className="py-2 pr-4 font-semibold">Unik</th>
                    <th className="py-2 pr-4 font-semibold">Outlier</th>
                    <th className="py-2 font-semibold">Ringkasan statistik</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {profile.columns.map((col, colIdx) => {
                    const stats = col.stats;
                    const isNumeric = "mean" in stats || "min" in stats;
                    const topValues =
                      !isNumeric && stats?.top_values && typeof stats.top_values === "object"
                        ? Object.entries(stats.top_values)
                            .slice(0, 3)
                            .map(([k, v]) => `${k} (${v})`)
                            .join(", ")
                        : null;

                    return (
                      <tr key={`${col.name}-${colIdx}`} className="hover:bg-slate-50">
                        <td className="py-2.5 pr-4 font-mono font-semibold text-slate-900">
                          {col.name}
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-slate-600">{col.dtype}</td>
                        <td className="py-2.5 pr-4">
                          <span
                            className={
                              col.missing_count > 0 ? "font-semibold text-amber-700" : "text-slate-600"
                            }
                          >
                            {col.missing_count} ({col.missing_pct}%)
                          </span>
                        </td>
                        <td className="py-2.5 pr-4 text-slate-700">
                          {formatNumberId(col.unique_count)}
                        </td>
                        <td className="py-2.5 pr-4">
                          <span
                            className={
                              col.outlier_count > 0 ? "font-semibold text-rose-700" : "text-slate-600"
                            }
                          >
                            {col.outlier_count}
                          </span>
                        </td>
                        <td className="py-2.5 font-mono text-[11px] text-slate-600">
                          {isNumeric
                            ? `min ${stats.min ?? "-"} · med ${stats.median ?? "-"} · mean ${
                                stats.mean ?? "-"
                              } · max ${stats.max ?? "-"}`
                            : topValues || "-"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {tab === "correlations" &&
            (profile.strong_correlations.length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-500">
                Tidak ditemukan pasangan kolom numerik dengan korelasi kuat (|r| ≥ 0.7).
              </p>
            ) : (
              <div className="space-y-2.5">
                {profile.strong_correlations.map((pair) => {
                  const pct = Math.min(100, Math.round(Math.abs(pair.r) * 100));
                  const positive = pair.r >= 0;
                  return (
                    <div
                      key={`${pair.col_a}-${pair.col_b}`}
                      className="rounded-xl border border-slate-200 p-3.5"
                    >
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-mono font-semibold text-slate-900">
                          {pair.col_a} ↔ {pair.col_b}
                        </span>
                        <span
                          className={`rounded-full px-2 py-0.5 font-mono font-semibold ${
                            positive
                              ? "bg-emerald-50 text-emerald-700"
                              : "bg-rose-50 text-rose-700"
                          }`}
                        >
                          r = {pair.r}
                        </span>
                      </div>
                      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                        <div
                          className={`h-full rounded-full ${
                            positive ? "bg-emerald-500" : "bg-rose-500"
                          }`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            ))}

          {tab === "sample" && (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    {sampleColumns.map((col, colIdx) => (
                      <th key={`${col}-${colIdx}`} className="whitespace-nowrap px-3 py-2 font-mono font-semibold">
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {profile.sample_rows.map((row, idx) => (
                    <tr key={idx} className="hover:bg-slate-50">
                      {sampleColumns.map((col, colIdx) => (
                        <td
                          key={`${col}-${colIdx}`}
                          className="max-w-xs truncate whitespace-nowrap px-3 py-2 font-mono text-slate-700"
                        >
                          {row[col] === null || row[col] === undefined ? (
                            <span className="italic text-slate-400">null</span>
                          ) : (
                            String(row[col])
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
