"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  BarChart3,
  BookOpen,
  FileSpreadsheet,
  FolderOpen,
  Loader2,
  LogOut,
  MoreVertical,
  Pencil,
  Plus,
  Search,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";

import {
  AuthError,
  clearStoredToken,
  createSession,
  deleteSession,
  fetchCurrentUser,
  formatNumberId,
  formatRelativeTimeId,
  listSessions,
  resolveAssetUrl,
  updateSession,
  uploadDataset,
  validateDatasetFile,
} from "@/lib/api";
import type { SessionSummary, User } from "@/types/api";

export default function DashboardPage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [user, setUser] = useState<User | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [showGuide, setShowGuide] = useState(false);
  const [pendingDeleteSession, setPendingDeleteSession] = useState<SessionSummary | null>(null);
  const [deleting, setDeleting] = useState(false);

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

  // Muat profil user sekali saat halaman dibuka (menghindari double-fetch sessions)
  useEffect(() => {
    let cancelled = false;
    fetchCurrentUser()
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .catch((err) => {
        if (!cancelled && !handleAuthRedirect(err)) {
          setError(err instanceof Error ? err.message : "Gagal memuat profil akun.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [handleAuthRedirect]);

  // Muat daftar sesi dengan debounce & AbortController agar tidak ada race condition pencarian
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      listSessions(searchQuery, { signal: controller.signal })
        .then((list) => {
          setSessions(list);
          setLoading(false);
        })
        .catch((err) => {
          if ((err as Error)?.name === "AbortError") return;
          setLoading(false);
          if (!handleAuthRedirect(err)) {
            setError(err instanceof Error ? err.message : "Gagal memuat sesi analisis.");
          }
        });
    }, searchQuery ? 220 : 0);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [searchQuery, handleAuthRedirect]);

  useEffect(() => {
    const closeMenus = () => setOpenMenuId(null);
    window.addEventListener("click", closeMenus);
    return () => window.removeEventListener("click", closeMenus);
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setShowGuide(false);
        if (!deleting) setPendingDeleteSession(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [deleting]);

  const handleFileSelected = async (file: File) => {
    setError(null);
    const validationErr = validateDatasetFile(file);
    if (validationErr) {
      setError(validationErr);
      return;
    }

    setUploading(true);
    setUploadStatus("Membuat sesi baru...");
    let createdSessionId: string | null = null;
    try {
      const baseTitle = file.name.replace(/\.(csv|xlsx)$/i, "").replace(/[_-]+/g, " ").trim();
      const rawTitle = `Analisis ${baseTitle || "Dataset"}`;
      const session = await createSession(rawTitle.slice(0, 150));
      createdSessionId = session.id;

      setUploadStatus("Mengunggah dataset ke cloud storage & membuat profil otomatis...");
      await uploadDataset(session.id, file);

      router.push(`/sesi/${session.id}`);
    } catch (err) {
      // Hapus sesi kosong jika upload gagal agar tidak menumpuk kartu "Belum ada dataset"
      if (createdSessionId) {
        deleteSession(createdSessionId).catch(() => undefined);
      }
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal mengunggah dataset.");
      }
      setUploading(false);
      setUploadStatus(null);
    }
  };

  const handleCreateEmptySession = async () => {
    setError(null);
    try {
      const created = await createSession("Sesi Analisis Baru");
      router.push(`/sesi/${created.id}`);
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal membuat sesi baru.");
      }
    }
  };

  const handleRenameSubmit = async (sessionId: string) => {
    const trimmed = renameText.trim().slice(0, 150);
    if (!trimmed) return;
    try {
      const updated = await updateSession(sessionId, { title: trimmed });
      setSessions((prev) => prev.map((s) => (s.id === sessionId ? updated : s)));
      setRenamingId(null);
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal mengubah nama sesi.");
      }
    }
  };

  const handleConfirmDelete = async () => {
    if (!pendingDeleteSession || deleting) return;
    setDeleting(true);
    try {
      await deleteSession(pendingDeleteSession.id);
      setSessions((prev) => prev.filter((s) => s.id !== pendingDeleteSession.id));
      setPendingDeleteSession(null);
      setOpenMenuId(null);
    } catch (err) {
      if (!handleAuthRedirect(err)) {
        setError(err instanceof Error ? err.message : "Gagal menghapus sesi.");
      }
    } finally {
      setDeleting(false);
    }
  };

  const handleLogout = () => {
    clearStoredToken();
    router.push("/auth?tab=masuk");
  };

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      {/* Sidebar kiri sesuai Wireframe 3 */}
      <aside className="hidden w-64 shrink-0 flex-col justify-between border-r border-slate-200 bg-white p-5 md:flex">
        <div>
          <Link href="/" className="flex items-center gap-2.5 font-semibold tracking-tight">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white">
              <Sparkles className="h-4 w-4" />
            </span>
            <span className="text-lg">Telisik</span>
          </Link>

          <nav className="mt-8 space-y-1.5 text-sm">
            <button
              type="button"
              className="flex w-full items-center gap-2.5 rounded-lg bg-slate-100 px-3 py-2.5 font-semibold text-slate-900"
            >
              <FolderOpen className="h-4 w-4" />
              Sesi analisis
            </button>
            <button
              type="button"
              onClick={() => setShowGuide(true)}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
            >
              <BookOpen className="h-4 w-4" />
              Panduan penggunaan
            </button>
          </nav>
        </div>

        <div className="border-t border-slate-200 pt-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-semibold text-white">
              {(user?.name || "U").slice(0, 2).toUpperCase()}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-semibold text-slate-900">
                {user?.name || "Memuat..."}
              </p>
              <button
                type="button"
                onClick={handleLogout}
                className="mt-0.5 inline-flex items-center gap-1 text-xs text-slate-500 hover:text-rose-600"
              >
                <LogOut className="h-3 w-3" />
                Keluar
              </button>
            </div>
          </div>
        </div>
      </aside>

      {/* Konten utama */}
      <main className="flex-1 px-5 py-6 sm:px-8 lg:px-10">
        <div className="mx-auto max-w-6xl">
          {/* Header bar */}
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center justify-between gap-2">
              <h1 className="text-2xl font-bold tracking-tight text-slate-950">Sesi analisis</h1>
              <div className="flex items-center gap-2 md:hidden">
                <button
                  type="button"
                  onClick={() => setShowGuide(true)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600"
                >
                  <BookOpen className="h-3.5 w-3.5" />
                  Panduan
                </button>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Keluar
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <div className="relative flex-1 sm:w-64 sm:flex-initial">
                <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Cari sesi atau file..."
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pr-3 pl-9 text-sm text-slate-900 outline-none focus:border-slate-900"
                />
              </div>

              <button
                type="button"
                onClick={handleCreateEmptySession}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-800"
              >
                <Plus className="h-4 w-4" />
                Sesi baru
              </button>
            </div>
          </div>

          {error && (
            <div
              role="alert"
              className="mt-5 flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
            >
              <div className="flex items-center gap-2.5">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                <span>{error}</span>
              </div>
              <button type="button" onClick={() => setError(null)} className="text-rose-500">
                <X className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* Dropzone upload CSV/Excel sesuai Wireframe 3 */}
          <section
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              const dropped = e.dataTransfer.files?.[0];
              if (dropped && !uploading) {
                void handleFileSelected(dropped);
              }
            }}
            className={`mt-6 rounded-2xl border-2 border-dashed p-8 text-center transition ${
              isDragging
                ? "border-slate-900 bg-slate-100"
                : "border-slate-300 bg-white hover:border-slate-400"
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.xlsx"
              className="hidden"
              onChange={(e) => {
                const chosen = e.target.files?.[0];
                if (chosen) {
                  void handleFileSelected(chosen);
                }
                e.target.value = "";
              }}
            />

            {uploading ? (
              <div className="flex flex-col items-center py-2">
                <Loader2 className="h-8 w-8 animate-spin text-slate-900" />
                <p className="mt-3 text-sm font-semibold text-slate-900">{uploadStatus}</p>
                <p className="mt-1 text-xs text-slate-500">
                  Menghitung missing value, outlier IQR, duplikat, dan korelasi kolom...
                </p>
              </div>
            ) : (
              <div className="flex flex-col items-center">
                <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                  <UploadCloud className="h-5 w-5" />
                </span>
                <p className="mt-3 text-base font-semibold text-slate-900">
                  Seret file CSV atau Excel (.xlsx) ke sini
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  atau pilih dari komputer · format .csv / .xlsx · maksimal 20 MB
                </p>
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="mt-4 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 shadow-2xs transition hover:bg-slate-100"
                >
                  Pilih file
                </button>
              </div>
            )}
          </section>

          {/* Grid sesi terakhir sesuai Wireframe 3 */}
          <section className="mt-8">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Sesi terakhir
            </h2>

            {loading ? (
              <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {[1, 2, 3].map((n) => (
                  <div
                    key={n}
                    className="h-52 animate-pulse rounded-xl border border-slate-200 bg-white p-4"
                  />
                ))}
              </div>
            ) : sessions.length === 0 ? (
              <div className="mt-4 rounded-xl border border-slate-200 bg-white p-10 text-center">
                <FileSpreadsheet className="mx-auto h-8 w-8 text-slate-400" />
                <p className="mt-3 text-sm font-semibold text-slate-800">
                  {searchQuery ? "Tidak ada sesi yang cocok" : "Belum ada sesi analisis"}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Unggah file CSV/Excel di atas atau klik &quot;Sesi baru&quot; untuk mulai EDA.
                </p>
              </div>
            ) : (
              <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {sessions.map((session) => {
                  const previewUrl = resolveAssetUrl(session.preview_chart_url);
                  const isRenaming = renamingId === session.id;

                  return (
                    <div
                      key={session.id}
                      className="group relative flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-2xs transition hover:border-slate-300 hover:shadow-sm"
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          {isRenaming ? (
                            <form
                              className="flex flex-1 items-center gap-1.5"
                              onSubmit={(e) => {
                                e.preventDefault();
                                void handleRenameSubmit(session.id);
                              }}
                            >
                              <input
                                autoFocus
                                maxLength={150}
                                value={renameText}
                                onChange={(e) => setRenameText(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Escape") setRenamingId(null);
                                }}
                                className="w-full rounded border border-slate-400 px-2 py-1 text-sm font-semibold outline-none"
                              />
                              <button
                                type="submit"
                                className="rounded bg-slate-900 px-2 py-1 text-xs text-white"
                              >
                                Simpan
                              </button>
                            </form>
                          ) : (
                            <Link
                              href={`/sesi/${session.id}`}
                              className="min-w-0 flex-1 font-semibold text-slate-900 hover:underline"
                            >
                              <p className="truncate text-sm">{session.title}</p>
                            </Link>
                          )}

                          <div
                            className="relative"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              aria-label="Menu sesi"
                              onClick={() =>
                                setOpenMenuId(openMenuId === session.id ? null : session.id)
                              }
                              className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                            >
                              <MoreVertical className="h-4 w-4" />
                            </button>

                            {openMenuId === session.id && (
                              <div className="absolute right-0 z-20 mt-1 w-40 rounded-lg border border-slate-200 bg-white py-1 shadow-lg">
                                <button
                                  type="button"
                                  onClick={() => {
                                    setRenamingId(session.id);
                                    setRenameText(session.title);
                                    setOpenMenuId(null);
                                  }}
                                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-slate-700 hover:bg-slate-50"
                                >
                                  <Pencil className="h-3.5 w-3.5" />
                                  Ubah nama
                                </button>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setPendingDeleteSession(session);
                                    setOpenMenuId(null);
                                  }}
                                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-rose-600 hover:bg-rose-50"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                  Hapus sesi
                                </button>
                              </div>
                            )}
                          </div>
                        </div>

                        <p className="mt-1 truncate text-xs text-slate-500">
                          {session.dataset_filename ? (
                            <>
                              {session.dataset_filename}
                              {session.dataset_row_count !== null &&
                                ` · ${formatNumberId(session.dataset_row_count)} baris`}
                            </>
                          ) : (
                            "Belum ada dataset"
                          )}
                        </p>

                        <Link
                          href={`/sesi/${session.id}`}
                          className="mt-3 flex h-28 items-center justify-center overflow-hidden rounded-lg border border-slate-100 bg-slate-50"
                        >
                          {previewUrl ? (
                            // eslint-disable-next-line @next/next/no-img-element
                            <img
                              src={previewUrl}
                              alt={`Pratinjau grafik ${session.title}`}
                              className="h-full w-full object-contain p-1"
                            />
                          ) : (
                            <div className="flex flex-col items-center text-slate-400">
                              <BarChart3 className="h-6 w-6" />
                              <span className="mt-1 text-[11px]">Belum ada grafik</span>
                            </div>
                          )}
                        </Link>
                      </div>

                      <div className="mt-3 flex items-center justify-between text-[11px] text-slate-500">
                        <span>Diubah {formatRelativeTimeId(session.updated_at)}</span>
                        {session.mentor_mode && (
                          <span className="rounded-full bg-amber-50 px-2 py-0.5 font-medium text-amber-700">
                            Mode Mentor
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      </main>

      {/* Modal Konfirmasi Hapus Sesi */}
      {pendingDeleteSession && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-session-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
          onClick={() => !deleting && setPendingDeleteSession(null)}
        >
          <div
            className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h2 id="delete-session-title" className="text-base font-bold text-slate-950">
              Hapus sesi analisis?
            </h2>
            <p className="mt-2 text-xs leading-relaxed text-slate-600">
              Sesi <strong className="text-slate-900">{pendingDeleteSession.title}</strong> beserta
              dataset, riwayat percakapan, grafik, dan file export-nya akan dihapus permanen.
            </p>
            <div className="mt-6 flex justify-end gap-2.5">
              <button
                type="button"
                disabled={deleting}
                onClick={() => setPendingDeleteSession(null)}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                Batal
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void handleConfirmDelete()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
              >
                {deleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Hapus permanen
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal Panduan Penggunaan */}
      {showGuide && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="guide-modal-title"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
          onClick={() => setShowGuide(false)}
        >
          <div
            className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 id="guide-modal-title" className="text-lg font-bold text-slate-900">
                Panduan singkat Telisik
              </h2>
              <button
                type="button"
                aria-label="Tutup panduan"
                onClick={() => setShowGuide(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <ol className="mt-4 space-y-3 text-sm text-slate-600">
              <li>
                <strong className="text-slate-900">1. Unggah CSV atau Excel (.xlsx, maks 20 MB):</strong>{" "}
                Telisik langsung memprofilkan missing value, outlier IQR, duplikat, dan korelasi di
                sandbox.
              </li>
              <li>
                <strong className="text-slate-900">2. Bertanya dalam Bahasa Indonesia:</strong>{" "}
                Agent Planner, Coder, dan Reviewer bekerja bertahap secara live lengkap dengan kode
                Python dan grafik.
              </li>
              <li>
                <strong className="text-slate-900">3. Aktifkan Mode Mentor:</strong> Dapatkan
                penjelasan alasan di balik setiap metode dan grafik untuk belajar EDA.
              </li>
              <li>
                <strong className="text-slate-900">4. Export hasil:</strong> Unduh seluruh proses
                analisis menjadi Jupyter Notebook (`.ipynb`) atau laporan PDF.
              </li>
            </ol>
            <div className="mt-6 flex justify-end">
              <button
                type="button"
                onClick={() => setShowGuide(false)}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
              >
                Mengerti
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
