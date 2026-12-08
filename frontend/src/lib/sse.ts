import { getApiBaseUrl, getStoredToken } from "@/lib/api";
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
}: StreamMessageOptions): Promise<void> {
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

  if (!response.ok || !response.body) {
    throw new Error(`Gagal membuka stream analisis (${response.status})`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const parsed = parseSseFrame(frame);
      if (parsed) {
        onEvent(parsed);
      }
    }
  }

  if (buffer.trim()) {
    const parsed = parseSseFrame(buffer);
    if (parsed) {
      onEvent(parsed);
    }
  }
}

function parseSseFrame(rawFrame: string): SSEEvent | null {
  let eventName = "";
  const dataLines: string[] = [];

  for (const line of rawFrame.split("\n")) {
    const trimmed = line.replace(/\r$/, "");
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
