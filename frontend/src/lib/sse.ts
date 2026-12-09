import { AuthError, clearStoredToken, getApiBaseUrl, getStoredToken } from "@/lib/api";
import type { SSEEvent } from "@/types/api";

export interface StreamMessageOptions {
  sessionId: string;
  content: string;
  mentorMode: boolean;
  llmProvider?: string;
  llmModel?: string;
  onEvent: (event: SSEEvent) => void;
  signal?: AbortSignal;
}

export interface StreamMessageResult {
  receivedDone: boolean;
}

/**
 * Membaca Server-Sent Events (SSE) dari endpoint POST /api/sessions/{id}/messages.
 * Memakai fetch + ReadableStream karena EventSource bawaan browser hanya mendukung GET.
 */
export async function streamSessionMessage({
  sessionId,
  content,
  mentorMode,
  llmProvider,
  llmModel,
  onEvent,
  signal,
}: StreamMessageOptions): Promise<StreamMessageResult> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const bodyPayload: Record<string, unknown> = { content, mentor_mode: mentorMode };
  if (llmProvider && llmModel) {
    bodyPayload.llm_provider = llmProvider;
    bodyPayload.llm_model = llmModel;
  }

  const response = await fetch(`${getApiBaseUrl()}/api/sessions/${sessionId}/messages`, {
    method: "POST",
    headers,
    body: JSON.stringify(bodyPayload),
    signal,
  });

  if (!response.ok) {
    let detail = `Gagal membuka stream analisis (${response.status})`;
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

    if (response.status === 401) {
      clearStoredToken();
      throw new AuthError(detail);
    }
    throw new Error(detail);
  }

  if (!response.body) {
    throw new Error("Server tidak mengembalikan stream analisis.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let receivedDone = false;

  const dispatchFrame = (rawFrame: string) => {
    const parsed = parseSseFrame(rawFrame);
    if (parsed) {
      if (parsed.event === "done") {
        receivedDone = true;
      }
      onEvent(parsed);
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      dispatchFrame(frame);
    }
  }

  buffer += decoder.decode();
  if (buffer.trim()) {
    for (const frame of buffer.split(/\r?\n\r?\n/)) {
      dispatchFrame(frame);
    }
  }

  return { receivedDone };
}

function parseSseFrame(rawFrame: string): SSEEvent | null {
  let eventName = "";
  const dataLines: string[] = [];

  for (const line of rawFrame.split("\n")) {
    const trimmed = line.replace(/\r$/, "");
    if (!trimmed || trimmed.startsWith(":")) {
      continue;
    }
    if (trimmed.startsWith("event:")) {
      eventName = trimmed.slice(6).trim();
    } else if (trimmed.startsWith("data:")) {
      dataLines.push(trimmed.slice(5).trim());
    }
  }

  if (!eventName || dataLines.length === 0) {
    return null;
  }

  try {
    const data = JSON.parse(dataLines.join("\n"));
    return { event: eventName, data } as SSEEvent;
  } catch {
    return null;
  }
}
