"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpenCheck,
  Cpu,
  Download,
  FileSpreadsheet,
  Loader2,
  Menu,
  Pencil,
  Plus,
  Send,
  Sparkles,
  Square,
  UploadCloud,
  X,
} from "lucide-react";

import {
  AssistantTurnCard,
  messageToAssistantTurn,
  type AssistantTurnView,
} from "@/components/workspace/AssistantTurnCard";
import { ExportModal } from "@/components/workspace/ExportModal";
import { ProfileModal } from "@/components/workspace/ProfileModal";
import {
  AuthError,
  createSession,
  fetchModels,
  formatNumberId,
  getSessionDetail,
  listSessions,
  updateSession,
  uploadDataset,
  validateDatasetFile,
} from "@/lib/api";
import { streamSessionMessage } from "@/lib/sse";
import type { ModelOption, SessionDetail, SessionSummary } from "@/types/api";

type ChatEntry =
  | { kind: "user"; id: string; content: string }
  | { kind: "assistant"; turn: AssistantTurnView };

export default function WorkspacePage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const sessionId = params.id;

  const fileInputRef = useRef<HTMLInputElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const savingTitleRef = useRef(false);

  const [session, setSession] = useState<SessionDetail | null>(null);
  const [recentSessions, setRecentSessions] = useState<SessionSummary[]>([]);
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [mentorMode, setMentorMode] = useState(false);
  const [question, setQuestion] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [uploadingDataset, setUploadingDataset] = useState(false);

  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [showProfileModal, setShowProfileModal] = useState(false);
  const [showExportModal, setShowExportModal] = useState(false);
  const [showMobileDrawer, setShowMobileDrawer] = useState(false);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [selectedModelKey, setSelectedModelKey] = useState<string>("");

  const handleAuthRedirect = useCallback(
    (err: unknown) => {
      if (err instanceof AuthError) {
        router.replace("/auth?tab=masuk");
        return true;
      }
      return false;
    },
    [router]
  );

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    setLoading(true);
    setError(null);
    setShowMobileDrawer(false);

    Promise.all([
      getSessionDetail(sessionId, controller.signal),
      listSessions(undefined, { includePreviews: false, signal: controller.signal }),
      fetchModels().catch(() => null),
    ])
      .then(([detail, allSessions, catalog]) => {
        if (cancelled) return;
        setSession(detail);
        setTitleDraft(detail.title);
        setMentorMode(detail.mentor_mode);
        setRecentSessions(allSessions);
        if (catalog) {
          setModels(catalog.models);
          setSelectedModelKey((prev) => {
            if (prev) return prev;
            const defaultKey = `${catalog.default_provider}::${catalog.default_model}`;
            const defaultOpt = catalog.models.find(
              (m) => `${m.provider}::${m.model}` === defaultKey && m.available
            );
            if (defaultOpt) return defaultKey;
            const firstAvail = catalog.models.find((m) => m.available);
            return firstAvail ? `${firstAvail.provider}::${firstAvail.model}` : defaultKey;
          });
        }

        const mapped: ChatEntry[] = detail.messages.map((msg) =>
          msg.role === "user"
            ? { kind: "user", id: msg.id, content: msg.content }
            : { kind: "assistant", turn: messageToAssistantTurn(msg) }
        );
        setEntries(mapped);
      })
      .catch((err) => {
        if (cancelled || (err as Error)?.name === "AbortError") return;
        if (!handleAuthRedirect(err)) {
          setError(err instanceof Error ? err.message : "Gagal memuat workspace analisis.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
      controller.abort();
      abortRef.current?.abort();
    };
  }, [sessionId, handleAuthRedirect]);

  useEffect(() => {
    if (!showMobileDrawer) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setShowMobileDrawer(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showMobileDrawer]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [entries.length, isStreaming]);

  const activeDataset = session?.datasets[0] ?? null;
  const profileSummary = activeDataset?.profile_json?.summary ?? null;

  const starterPrompts = useMemo(() => {
    if (!activeDataset?.profile_json) return [];
    const cols = activeDataset.profile_json.columns.map((c) => c.name);
    const list = [
      "Berikan ringkasan EDA lengkap beserta distribusi kolom utama dan grafiknya",
      "Apa temuan paling menarik dan anomali/outlier utama pada dataset ini?",
    ];
    if (activeDataset.profile_json.summary.strong_correlations_count > 0) {
      list.push("Visualisasikan hubungan antar kolom yang memiliki korelasi paling kuat");
    } else if (cols.length >= 2) {
      list.push(`Bandingkan pola antara kolom ${cols[0]} dan ${cols[1]}`);
    }
    return list;
  }, [activeDataset]);

  const handleToggleMentor = async () => {
    const nextValue = !mentorMode;
    setMentorMode(nextValue);
    try {
      await updateSession(sessionId, { mentor_mode: nextValue });
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setMentorMode(!nextValue);
      }
    }
  };

  const handleSaveTitle = async () => {
    if (savingTitleRef.current) return;
    const trimmed = titleDraft.trim().slice(0, 150);
    setEditingTitle(false);
    if (!session || !trimmed || trimmed === session.title) {
      setTitleDraft(session?.title ?? "");
      return;
    }
    savingTitleRef.current = true;
    try {
      await updateSession(sessionId, { title: trimmed });
      setSession((prev) => (prev ? { ...prev, title: trimmed } : prev));
      setRecentSessions((prev) =>
        prev.map((s) => (s.id === sessionId ? { ...s, title: trimmed } : s))
      );
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setTitleDraft(session.title);
      }
    } finally {
      savingTitleRef.current = false;
    }
  };

  const handleUploadInWorkspace = async (file: File) => {
    if (isStreaming || uploadingDataset) return;
    setError(null);
    const validationErr = validateDatasetFile(file);
    if (validationErr) {
      setError(validationErr);
      return;
    }

    setUploadingDataset(true);
    try {
      const ds = await uploadDataset(sessionId, file);
      setSession((prev) => (prev ? { ...prev, datasets: [ds, ...prev.datasets] } : prev));
      setShowMobileDrawer(false);
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal mengunggah dataset.");
      }
    } finally {
      setUploadingDataset(false);
    }
  };

  const handleCreateNewSession = async () => {
    try {
      const created = await createSession("Sesi Analisis Baru", mentorMode);
      setShowMobileDrawer(false);
      router.push(`/sesi/${created.id}`);
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal membuat sesi baru.");
      }
    }
  };

  const updateLastAssistantTurn = (updater: (turn: AssistantTurnView) => AssistantTurnView) => {
    setEntries((prev) => {
      const copy = [...prev];
      const idx = copy.length - 1;
      if (idx >= 0 && copy[idx].kind === "assistant") {
        copy[idx] = { kind: "assistant", turn: updater(copy[idx].turn) };
      }
      return copy;
    });
  };

  const handleSendQuestion = async (overrideText?: string) => {
    const content = (overrideText ?? question).trim();
    if (!content || isStreaming) return;
    if (content.length > 4000) {
      setError("Pertanyaan terlalu panjang (maksimal 4.000 karakter).");
      return;
    }
    if (!activeDataset) {
      setError("Unggah file CSV atau Excel (.csv, .xlsx) terlebih dahulu sebelum mengajukan pertanyaan.");
      return;
    }

    setError(null);
    setQuestion("");
    setIsStreaming(true);

    const tempUserId = `user-${Date.now()}`;
    const tempAssistantId = `assistant-${Date.now()}`;
    let receivedAck = false;

    setEntries((prev) => [
      ...prev,
      { kind: "user", id: tempUserId, content },
      {
        kind: "assistant",
        turn: {
          id: tempAssistantId,
          plannerSteps: [],
          coderSteps: [],
          activeCoder: null,
          verified: null,
          insight: "",
          mentorNotes: null,
          errorMessage: null,
          isStreaming: true,
        },
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    const [chosenProvider, chosenModel] = selectedModelKey.includes("::")
      ? selectedModelKey.split("::", 2)
      : [undefined, undefined];

    try {
      const streamRes = await streamSessionMessage({
        sessionId,
        content,
        mentorMode,
        llmProvider: chosenProvider,
        llmModel: chosenModel,
        signal: controller.signal,
        onEvent: (evt) => {
          switch (evt.event) {
            case "session_ack":
              receivedAck = true;
              updateLastAssistantTurn((t) => ({ ...t, id: evt.data.message_id }));
              break;
            case "planner_done":
              updateLastAssistantTurn((t) => ({ ...t, plannerSteps: evt.data.steps }));
              break;
            case "coder_running":
              updateLastAssistantTurn((t) => ({ ...t, activeCoder: evt.data }));
              break;
            case "step_result":
              updateLastAssistantTurn((t) => ({
                ...t,
                activeCoder: null,
                coderSteps: [
                  ...t.coderSteps,
                  {
                    id: evt.data.step_id,
                    step_order: evt.data.step_order,
                    code: evt.data.code,
                    output_text: evt.data.output_text,
                    chart_url: evt.data.chart_url,
                    status: evt.data.status,
                    attempt: evt.data.attempt,
                    duration_ms: evt.data.duration_ms,
                  },
                ],
              }));
              break;
            case "reviewer_done":
              updateLastAssistantTurn((t) => ({
                ...t,
                activeCoder: null,
                insight: evt.data.insight,
                verified: evt.data.verified,
                mentorNotes: evt.data.mentor_notes,
              }));
              break;
            case "error":
              updateLastAssistantTurn((t) => ({
                ...t,
                activeCoder: null,
                errorMessage: evt.data.message,
              }));
              break;
            case "done":
              updateLastAssistantTurn((t) => ({
                ...t,
                activeCoder: null,
                isStreaming: false,
              }));
              break;
          }
        },
      });

      // Jika koneksi stream putus diam-diam sebelum event "done", hentikan spinner dengan bersih
      if (!streamRes.receivedDone) {
        updateLastAssistantTurn((t) => ({
          ...t,
          activeCoder: null,
          isStreaming: false,
          errorMessage:
            t.errorMessage ||
            (t.insight ? null : "Koneksi ke server terputus sebelum analisis selesai. Coba muat ulang."),
        }));
      }
    } catch (err) {
      if (handleAuthRedirect(err)) {
        return;
      }
      if ((err as Error)?.name === "AbortError") {
        updateLastAssistantTurn((t) => ({
          ...t,
          activeCoder: null,
          isStreaming: false,
          errorMessage: "Proses analisis dihentikan oleh pengguna.",
        }));
      } else if (!receivedAck) {
        // Request gagal sebelum pesan masuk server: kembalikan pertanyaan user & hapus bubble kosong
        setEntries((prev) =>
          prev.filter(
            (e) =>
              !(e.kind === "user" && e.id === tempUserId) &&
              !(e.kind === "assistant" && e.turn.id === tempAssistantId)
          )
        );
        setQuestion(content);
        setError(err instanceof Error ? err.message : "Gagal memulai analisis.");
      } else {
        updateLastAssistantTurn((t) => ({
          ...t,
          activeCoder: null,
          isStreaming: false,
          errorMessage: err instanceof Error ? err.message : "Koneksi stream terputus.",
        }));
      }
    } finally {
      setIsStreaming(false);
      abortRef.current = null;
    }
  };

  const sidebarContent = (
    <>
      {/* 1. Info Dataset */}
      <div className="rounded-xl border border-slate-200 p-3.5">
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
            Dataset
          </p>
          <button
            type="button"
            disabled={uploadingDataset || isStreaming}
            onClick={() => fileInputRef.current?.click()}
            className="text-[11px] font-medium text-slate-600 underline underline-offset-2 hover:text-slate-950 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {activeDataset ? "Ganti" : "Unggah"}
          </button>
        </div>

        {uploadingDataset ? (
          <div className="mt-2.5 flex items-center gap-2 text-xs text-slate-600">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <span>Memprofilkan dataset...</span>
          </div>
        ) : activeDataset ? (
          <div className="mt-2">
            <p className="truncate font-mono text-xs font-semibold text-slate-900">
              {activeDataset.filename}
            </p>
            <p className="mt-0.5 text-xs text-slate-500">
              {formatNumberId(activeDataset.row_count)} baris ·{" "}
              {formatNumberId(activeDataset.column_count)} kolom
            </p>
          </div>
        ) : (
          <button
            type="button"
            disabled={isStreaming}
            onClick={() => fileInputRef.current?.click()}
            className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-lg border border-dashed border-slate-300 py-3 text-xs font-medium text-slate-600 hover:border-slate-500 hover:text-slate-900 disabled:opacity-40"
          >
            <UploadCloud className="h-4 w-4" />
            Pilih CSV / Excel (.xlsx)
          </button>
        )}
      </div>

      {/* 2. Profil Otomatis */}
      <div className="rounded-xl border border-slate-200 p-3.5">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
          Profil otomatis
        </p>
        {profileSummary ? (
          <>
            <dl className="mt-2.5 space-y-1.5 text-xs">
              <div className="flex items-center justify-between">
                <dt className="text-slate-600">Missing value</dt>
                <dd className="font-semibold text-slate-900">
                  {profileSummary.missing_columns_count} kolom
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-slate-600">Outlier</dt>
                <dd className="font-semibold text-slate-900">
                  {formatNumberId(profileSummary.outlier_rows_count)} baris
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-slate-600">Duplikat</dt>
                <dd className="font-semibold text-slate-900">
                  {formatNumberId(profileSummary.duplicate_rows_count)}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-slate-600">Korelasi kuat</dt>
                <dd className="font-semibold text-slate-900">
                  {profileSummary.strong_correlations_count} pasang
                </dd>
              </div>
            </dl>
            <button
              type="button"
              onClick={() => {
                setShowMobileDrawer(false);
                setShowProfileModal(true);
              }}
              className="mt-3 text-xs font-semibold text-slate-900 underline underline-offset-2 hover:text-slate-600"
            >
              Lihat profil lengkap
            </button>
          </>
        ) : (
          <p className="mt-2 text-xs text-slate-400">
            Profil otomatis muncul setelah dataset diunggah.
          </p>
        )}
      </div>

      {/* Pemilih model AI untuk layar kecil (<640px) */}
      {models.length > 0 && (
        <div className="rounded-xl border border-slate-200 p-3.5 sm:hidden">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
            Model AI
          </p>
          <select
            aria-label="Pilih model AI (mobile)"
            value={selectedModelKey}
            disabled={isStreaming}
            onChange={(e) => setSelectedModelKey(e.target.value)}
            className="mt-2 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs font-medium text-slate-800 outline-none focus:border-slate-900 disabled:opacity-50"
          >
            {models.map((m) => (
              <option
                key={`${m.provider}::${m.model}`}
                value={`${m.provider}::${m.model}`}
                disabled={!m.available}
              >
                {m.label} {m.available ? `(${m.tag})` : "(API key belum diatur)"}
              </option>
            ))}
          </select>
        </div>
      )}

      {/* 3. Riwayat Sesi */}
      <div className="flex min-h-0 flex-1 flex-col rounded-xl border border-slate-200 p-3.5">
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
            Riwayat sesi
          </p>
          <button
            type="button"
            onClick={handleCreateNewSession}
            title="Buat sesi baru"
            className="rounded p-0.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>
        <div className="mt-2 space-y-1 overflow-y-auto">
          {recentSessions.map((item) => (
            <Link
              key={item.id}
              href={`/sesi/${item.id}`}
              onClick={() => setShowMobileDrawer(false)}
              className={`block truncate rounded-lg px-2.5 py-1.5 text-xs transition ${
                item.id === sessionId
                  ? "bg-slate-100 font-semibold text-slate-950"
                  : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
              }`}
            >
              {item.title}
            </Link>
          ))}
        </div>
      </div>
    </>
  );

  return (
    <div className="flex h-screen flex-col bg-slate-50 text-slate-900">
      <input
        ref={fileInputRef}
        type="file"
        accept=".csv,.xlsx"
        className="hidden"
        onChange={(e) => {
          const chosen = e.target.files?.[0];
          if (chosen) void handleUploadInWorkspace(chosen);
          e.target.value = "";
        }}
      />

      {/* Header Workspace sesuai Wireframe 4 */}
      <header className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-200 bg-white px-4 py-3 sm:px-5">
        <div className="flex min-w-0 items-center gap-2 text-sm">
          <button
            type="button"
            aria-label="Buka panel dataset & riwayat sesi"
            onClick={() => setShowMobileDrawer(true)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-100 lg:hidden"
          >
            <Menu className="h-4 w-4" />
          </button>

          <Link
            href="/dashboard"
            className="flex shrink-0 items-center gap-2 font-semibold text-slate-900 hover:opacity-80"
          >
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-900 text-white">
              <Sparkles className="h-3.5 w-3.5" />
            </span>
            <span className="hidden sm:inline">Telisik</span>
          </Link>
          <span className="hidden text-slate-300 sm:inline">/</span>

          {editingTitle ? (
            <input
              autoFocus
              maxLength={150}
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={() => void handleSaveTitle()}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void handleSaveTitle();
                }
                if (e.key === "Escape") {
                  setTitleDraft(session?.title ?? "");
                  setEditingTitle(false);
                }
              }}
              className="w-40 rounded border border-slate-400 px-2 py-0.5 text-sm font-medium text-slate-900 outline-none sm:w-64"
            />
          ) : (
            <button
              type="button"
              onClick={() => setEditingTitle(true)}
              className="group flex min-w-0 items-center gap-1.5 rounded px-1.5 py-0.5 text-slate-700 hover:bg-slate-100"
              title="Klik untuk ubah judul sesi"
            >
              <span className="truncate font-medium">
                {session?.title || "Memuat sesi..."}
              </span>
              <Pencil className="h-3 w-3 shrink-0 text-slate-400 opacity-0 group-hover:opacity-100" />
            </button>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {models.length > 0 && (
            <div className="relative hidden items-center sm:flex">
              <Cpu className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-500" />
              <select
                aria-label="Pilih model AI"
                value={selectedModelKey}
                disabled={isStreaming}
                onChange={(e) => setSelectedModelKey(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white py-1.5 pr-7 pl-8 text-xs font-medium text-slate-800 outline-none transition hover:bg-slate-50 focus:border-slate-900 disabled:opacity-50"
              >
                {models.map((m) => (
                  <option
                    key={`${m.provider}::${m.model}`}
                    value={`${m.provider}::${m.model}`}
                    disabled={!m.available}
                  >
                    {m.label} {m.available ? `(${m.tag})` : "(API key belum diatur)"}
                  </option>
                ))}
              </select>
            </div>
          )}

          <button
            type="button"
            disabled={loading || !session}
            onClick={() => setShowExportModal(true)}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 sm:px-3.5"
          >
            <Download className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Export hasil</span>
            <span className="sm:hidden">Export</span>
          </button>
        </div>
      </header>

      {/* Body: Sidebar kiri + Area Chat */}
      <div className="flex min-h-0 flex-1">
        {/* Sidebar kiri desktop */}
        <aside className="hidden w-72 shrink-0 flex-col gap-4 overflow-y-auto border-r border-slate-200 bg-white p-4 lg:flex">
          {sidebarContent}
        </aside>

        {/* Drawer mobile/tablet (<1024px) */}
        {showMobileDrawer && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Panel dataset dan riwayat sesi"
            className="fixed inset-0 z-40 flex bg-slate-900/50 backdrop-blur-xs lg:hidden"
            onClick={() => setShowMobileDrawer(false)}
          >
            <aside
              className="flex h-full w-80 max-w-[85vw] flex-col gap-4 overflow-y-auto bg-white p-4 shadow-xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <span className="text-sm font-bold text-slate-900">Panel Workspace</span>
                <button
                  type="button"
                  aria-label="Tutup panel"
                  onClick={() => setShowMobileDrawer(false)}
                  className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
              {sidebarContent}
            </aside>
          </div>
        )}

        {/* Area Utama: Thread Analisis + Input Bar */}
        <section className="flex min-w-0 flex-1 flex-col">
          <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8">
            <div className="mx-auto max-w-4xl space-y-5">
              {error && (
                <div
                  role="alert"
                  className="flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
                >
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                    <span>{error}</span>
                  </div>
                  <button type="button" onClick={() => setError(null)}>
                    <X className="h-4 w-4" />
                  </button>
                </div>
              )}

              {loading ? (
                <div className="flex items-center justify-center py-20 text-sm text-slate-500">
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  Memuat sesi analisis...
                </div>
              ) : entries.length === 0 ? (
                <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-2xs">
                  <FileSpreadsheet className="mx-auto h-9 w-9 text-slate-400" />
                  <h2 className="mt-3 text-base font-bold text-slate-900">
                    {activeDataset
                      ? `Siap menganalisis ${activeDataset.filename}`
                      : "Unggah dataset untuk memulai EDA"}
                  </h2>
                  <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-slate-500">
                    {activeDataset
                      ? "Ajukan pertanyaan dalam Bahasa Indonesia di bawah. Agent Planner, Coder, dan Reviewer akan menampilkan kode, grafik, dan insight secara live."
                      : "Pilih file CSV atau Excel (.xlsx, maks 20 MB) agar Telisik bisa membuat profil data otomatis."}
                  </p>

                  {!activeDataset ? (
                    <button
                      type="button"
                      disabled={uploadingDataset}
                      onClick={() => fileInputRef.current?.click()}
                      className="mt-5 inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800"
                    >
                      <UploadCloud className="h-4 w-4" />
                      Unggah CSV / Excel (.xlsx)
                    </button>
                  ) : (
                    <div className="mt-6 flex flex-wrap justify-center gap-2">
                      {starterPrompts.map((prompt) => (
                        <button
                          key={prompt}
                          type="button"
                          onClick={() => void handleSendQuestion(prompt)}
                          className="rounded-full border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs text-slate-700 transition hover:border-slate-400 hover:bg-white hover:text-slate-950"
                        >
                          {prompt}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                entries.map((entry) =>
                  entry.kind === "user" ? (
                    <div key={entry.id} className="flex justify-end">
                      <div className="max-w-[80%] rounded-2xl rounded-br-sm bg-slate-900 px-4 py-3 text-sm text-white shadow-2xs">
                        {entry.content}
                      </div>
                    </div>
                  ) : (
                    <AssistantTurnCard key={entry.turn.id} turn={entry.turn} />
                  )
                )
              )}

              <div ref={bottomRef} />
            </div>
          </div>

          {/* Footer Input Bar sesuai Wireframe 4 item #7 */}
          <div className="shrink-0 border-t border-slate-200 bg-white px-4 py-3.5 sm:px-8">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleSendQuestion();
              }}
              className="mx-auto flex max-w-4xl items-end gap-3"
            >
              <div className="flex-1 rounded-xl border border-slate-300 bg-slate-50 px-3.5 py-2 focus-within:border-slate-900 focus-within:bg-white">
                <textarea
                  rows={1}
                  maxLength={4000}
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void handleSendQuestion();
                    }
                  }}
                  disabled={isStreaming}
                  placeholder={
                    activeDataset
                      ? "Tanya soal data Anda... (Enter untuk kirim)"
                      : "Unggah dataset terlebih dahulu..."
                  }
                  className="max-h-32 w-full resize-none bg-transparent text-sm text-slate-900 outline-none placeholder:text-slate-400"
                />
              </div>

              {/* Toggle Mode Mentor */}
              <button
                type="button"
                role="switch"
                aria-checked={mentorMode}
                onClick={() => void handleToggleMentor()}
                className={`inline-flex shrink-0 items-center gap-2 rounded-xl border px-3 py-2.5 text-xs font-semibold transition ${
                  mentorMode
                    ? "border-amber-300 bg-amber-50 text-amber-900"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                }`}
                title="Mode Mentor menjelaskan alasan di balik tiap langkah analisis"
              >
                <BookOpenCheck className="h-4 w-4" />
                <span className="hidden sm:inline">Mode Mentor</span>
                <span
                  className={`flex h-4 w-7 items-center rounded-full p-0.5 transition ${
                    mentorMode ? "bg-amber-600" : "bg-slate-300"
                  }`}
                >
                  <span
                    className={`h-3 w-3 rounded-full bg-white transition-transform ${
                      mentorMode ? "translate-x-3" : "translate-x-0"
                    }`}
                  />
                </span>
              </button>

              {isStreaming ? (
                <button
                  type="button"
                  onClick={() => abortRef.current?.abort()}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-rose-700"
                >
                  <Square className="h-3.5 w-3.5 fill-current" />
                  Hentikan
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!question.trim() || !activeDataset}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Send className="h-3.5 w-3.5" />
                  Kirim
                </button>
              )}
            </form>
          </div>
        </section>
      </div>

      {/* Modal Profil Lengkap */}
      {showProfileModal && activeDataset && (
        <ProfileModal dataset={activeDataset} onClose={() => setShowProfileModal(false)} />
      )}

      {/* Modal Export (.ipynb & PDF — Wireframe 5) */}
      {showExportModal && session && (
        <ExportModal
          sessionId={sessionId}
          sessionTitle={session.title}
          defaultIncludeMentor={mentorMode}
          onAuthError={handleAuthRedirect}
          onClose={() => setShowExportModal(false)}
        />
      )}
    </div>
  );
}
