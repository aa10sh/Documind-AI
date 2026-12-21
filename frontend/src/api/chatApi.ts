import type { LanguageMode } from "../types/auth";
import type {
  ChatMessage,
  ChatTurnResponse,
  Citation,
  StreamStage,
  ThreadItem,
  VoiceTranscriptionResponse,
} from "../types/chat";
import {
  API_BASE_URL,
  ApiError,
  apiRequest,
  getCsrfToken,
  parseErrorResponse,
} from "./client";

export async function listThreads(): Promise<{ threads: ThreadItem[]; max_threads: number }> {
  return apiRequest<{ threads: ThreadItem[]; max_threads: number }>("/threads");
}

export async function createThread(
  title = "New Chat",
  language_mode: LanguageMode = "auto",
): Promise<ThreadItem> {
  return apiRequest<ThreadItem>("/threads", {
    method: "POST",
    body: JSON.stringify({ title, language_mode }),
  });
}

export async function updateThread(
  threadId: string,
  payload: { title?: string; language_mode?: LanguageMode },
): Promise<ThreadItem> {
  return apiRequest<ThreadItem>(`/threads/${threadId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function setThreadDocumentFilters(
  threadId: string,
  documentIds: string[],
): Promise<ThreadItem> {
  return apiRequest<ThreadItem>(`/threads/${threadId}/documents`, {
    method: "PUT",
    body: JSON.stringify({ document_ids: documentIds }),
  });
}

export async function resetThread(threadId: string): Promise<{ deleted_messages: number }> {
  return apiRequest<{ deleted_messages: number }>(`/threads/${threadId}/reset`, {
    method: "POST",
  });
}

export async function deleteThread(threadId: string): Promise<void> {
  await apiRequest(`/threads/${threadId}`, { method: "DELETE" });
}

export async function listMessages(threadId: string): Promise<ChatMessage[]> {
  const data = await apiRequest<{ thread_id: string; messages: ChatMessage[] }>(
    `/threads/${threadId}/messages`,
  );
  return data.messages;
}

export async function sendMessageFallback(
  threadId: string,
  payload: {
    question: string;
    input_type: "text" | "voice";
    language_mode?: LanguageMode;
    client_request_id: string;
  },
): Promise<ChatTurnResponse> {
  return apiRequest<ChatTurnResponse>(`/threads/${threadId}/messages`, {
    method: "POST",
    body: JSON.stringify(payload),
    timeoutMs: 120000,
  });
}

export interface StreamCallbacks {
  onProgress: (stage: StreamStage, message: string) => void;
  onToken: (text: string) => void;
  onCitation: (citations: Citation[]) => void;
  onCompleted: (payload: {
    message_id: string;
    answer: string;
    detected_language: string;
    total_input_tokens: number;
    citations: Citation[];
    reused_cached_response: boolean;
  }) => void;
  onError: (code: string, message: string) => void;
}

export async function streamMessage(
  threadId: string,
  payload: {
    question: string;
    input_type: "text" | "voice";
    language_mode?: LanguageMode;
    client_request_id: string;
  },
  callbacks: StreamCallbacks,
  signal: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  const csrf = getCsrfToken();
  if (csrf) headers["X-CSRF-Token"] = csrf;

  const res = await fetch(`${API_BASE_URL}/threads/${threadId}/messages/stream`, {
    method: "POST",
    headers,
    credentials: "include",
    body: JSON.stringify(payload),
    signal,
  });

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  if (!res.body) {
    throw new ApiError(0, "stream_unsupported", "Streaming response body unavailable.");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchFrame = (rawFrame: string) => {
    let eventName = "";
    const dataLines: string[] = [];
    for (const line of rawFrame.split(/\r?\n/)) {
      if (line.startsWith(":") || !line.trim()) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!eventName || dataLines.length === 0) return;

    try {
      const parsed = JSON.parse(dataLines.join("\n"));
      if (eventName === "progress") {
        callbacks.onProgress(parsed.stage, parsed.message || parsed.stage);
      } else if (eventName === "token") {
        callbacks.onToken(parsed.text || "");
      } else if (eventName === "citation") {
        callbacks.onCitation(parsed.citations || []);
      } else if (eventName === "completed") {
        callbacks.onCompleted(parsed);
      } else if (eventName === "error") {
        callbacks.onError(parsed.code || "stream_error", parsed.message || "Streaming failed.");
      }
    } catch {
      // Ignore malformed keep-alive or partial chunk JSON safely.
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      dispatchFrame(frame);
    }
  }
  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}

export async function transcribeVoice(
  audioBlob: Blob,
  filename: string,
  languageHint: LanguageMode,
): Promise<VoiceTranscriptionResponse> {
  const form = new FormData();
  form.append("file", audioBlob, filename);
  form.append("language_hint", languageHint);
  return apiRequest<VoiceTranscriptionResponse>("/voice/transcribe", {
    method: "POST",
    body: form,
    timeoutMs: 60000,
  });
}
