import type {
  AuthResponse,
  Dataset,
  ExportRecord,
  ExportRequest,
  HealthResponse,
  ModelsCatalogResponse,
  SessionDetail,
  SessionSummary,
  User,
} from "@/types/api";

const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(
  /\/$/,
  ""
);
const TOKEN_STORAGE_KEY = "telisik_access_token";

export class AuthError extends Error {
  constructor(message = "Sesi login sudah berakhir. Silakan masuk kembali.") {
    super(message);
    this.name = "AuthError";
  }
}

export function getApiBaseUrl(): string {
  return API_BASE_URL;
}

export function resolveAssetUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("data:")) {
    return url;
  }
  return `${API_BASE_URL}${url.startsWith("/") ? url : `/${url}`}`;
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function clearStoredToken(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(init.headers);

  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  });

  if (!response.ok) {
    let detail = `Permintaan gagal (${response.status})`;
    try {
      const errBody = await response.json();
      if (typeof errBody?.detail === "string") {
        detail = errBody.detail;
      } else if (Array.isArray(errBody?.detail) && errBody.detail[0]?.msg) {
        detail = String(errBody.detail[0].msg);
      }
    } catch {
      // Gunakan fallback message jika body bukan JSON
    }

    if (response.status === 401 && !path.startsWith("/api/auth/login")) {
      clearStoredToken();
      throw new AuthError(detail);
    }
    throw new Error(detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export async function fetchHealth(checkDb = false): Promise<HealthResponse> {
  return apiFetch<HealthResponse>(`/api/health?check_db=${checkDb ? "true" : "false"}`, {
    cache: "no-store",
  });
}

export async function fetchModels(): Promise<ModelsCatalogResponse> {
  return apiFetch<ModelsCatalogResponse>("/api/models", { cache: "no-store" });
}

// === Auth (UC-01, UC-02) ===

export async function registerUser(input: {
  name: string;
  email: string;
  password: string;
}): Promise<AuthResponse> {
  const data = await apiFetch<AuthResponse>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify(input),
  });
  setStoredToken(data.access_token);
  return data;
}

export async function loginUser(input: {
  email: string;
  password: string;
}): Promise<AuthResponse> {
  const data = await apiFetch<AuthResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(input),
  });
  setStoredToken(data.access_token);
  return data;
}

export async function fetchCurrentUser(): Promise<User> {
  return apiFetch<User>("/api/auth/me", { cache: "no-store" });
}

// === Sessions (UC-03, UC-09) ===

export async function listSessions(query?: string): Promise<SessionSummary[]> {
  const qs = query?.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  return apiFetch<SessionSummary[]>(`/api/sessions${qs}`, { cache: "no-store" });
}

export async function createSession(
  title = "Sesi Analisis Baru",
  mentorMode = false
): Promise<SessionSummary> {
  return apiFetch<SessionSummary>("/api/sessions", {
    method: "POST",
    body: JSON.stringify({ title, mentor_mode: mentorMode }),
  });
}

export async function getSessionDetail(sessionId: string): Promise<SessionDetail> {
  return apiFetch<SessionDetail>(`/api/sessions/${sessionId}`, { cache: "no-store" });
}

export async function updateSession(
  sessionId: string,
  payload: { title?: string; mentor_mode?: boolean }
): Promise<SessionSummary> {
  return apiFetch<SessionSummary>(`/api/sessions/${sessionId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteSession(sessionId: string): Promise<void> {
  await apiFetch<void>(`/api/sessions/${sessionId}`, {
    method: "DELETE",
  });
}

// === Datasets (UC-04, UC-05) ===

interface DatasetUploadUrlResponse {
  mode: "direct" | "proxy";
  upload_url: string | null;
  storage_path: string;
}

export async function uploadDataset(sessionId: string, file: File): Promise<Dataset> {
  // 1. Minta tiket presigned direct upload ke Supabase Storage (melewati limit 4,5 MB Vercel)
  const ticket = await apiFetch<DatasetUploadUrlResponse>(
    `/api/sessions/${sessionId}/datasets/upload-url`,
    {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        file_size: file.size,
      }),
    }
  );

  if (ticket.mode === "direct" && ticket.upload_url) {
    const putResp = await fetch(ticket.upload_url, {
      method: "PUT",
      headers: {
        "Content-Type": file.type || "application/octet-stream",
      },
      body: file,
    });

    if (!putResp.ok) {
      throw new Error(`Gagal mengunggah file ke storage (${putResp.status}). Coba ulangi.`);
    }

    return apiFetch<Dataset>(`/api/sessions/${sessionId}/datasets/complete`, {
      method: "POST",
      body: JSON.stringify({
        storage_path: ticket.storage_path,
        filename: file.name,
      }),
    });
  }

  // Fallback mode lokal (STORAGE_PROVIDER=local)
  const form = new FormData();
  form.append("file", file);
  return apiFetch<Dataset>(`/api/sessions/${sessionId}/datasets`, {
    method: "POST",
    body: form,
  });
}

// === Exports (UC-11) ===

export async function createExport(
  sessionId: string,
  payload: ExportRequest
): Promise<ExportRecord> {
  return apiFetch<ExportRecord>(`/api/sessions/${sessionId}/exports`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function downloadExportFile(
  downloadUrl: string,
  fallbackFilename: string
): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const fullUrl = resolveAssetUrl(downloadUrl) || downloadUrl;
  const response = await fetch(fullUrl, { headers });
  if (!response.ok) {
    throw new Error(`Gagal mengunduh file hasil export (${response.status})`);
  }

  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/i);
  const filename = match?.[1] || fallbackFilename;

  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

// === Formatters ===

export function formatRelativeTimeId(isoDate: string): string {
  const now = Date.now();
  const then = new Date(isoDate).getTime();
  if (Number.isNaN(then)) return "";
  const diffSec = Math.max(0, Math.floor((now - then) / 1000));

  if (diffSec < 60) return "Baru saja";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} menit lalu`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours} jam lalu`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays === 1) return "Kemarin";
  if (diffDays < 7) return `${diffDays} hari lalu`;
  const diffWeeks = Math.floor(diffDays / 7);
  if (diffWeeks < 5) return `${diffWeeks} minggu lalu`;
  const diffMonths = Math.floor(diffDays / 30);
  return `${diffMonths} bulan lalu`;
}

export function formatNumberId(value: number): string {
  return new Intl.NumberFormat("id-ID").format(value);
}
