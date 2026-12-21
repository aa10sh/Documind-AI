import type { DetectedLanguage, LanguageMode } from "./auth";

export interface ThreadItem {
  id: string;
  slot_number: number;
  title: string;
  language_mode: LanguageMode;
  document_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface Citation {
  document_id: string;
  filename: string;
  page_number: number | null;
  chunk_index?: number | null;
  score?: number | null;
  document_deleted: boolean;
}

export type MessageStatus = "in_progress" | "completed" | "failed" | "interrupted";

export interface ChatMessage {
  id: string;
  thread_id: string;
  role: "user" | "assistant" | "system";
  status: MessageStatus;
  client_request_id: string | null;
  input_type: "text" | "voice";
  original_language: DetectedLanguage;
  content: string;
  citations: Citation[];
  token_count: number;
  created_at: string;
}

export interface ChatTurnResponse {
  request_id: string;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
  citations: Citation[];
  detected_language: DetectedLanguage;
  total_input_tokens: number;
  reused_cached_response: boolean;
}

export type StreamStage =
  | "request_received"
  | "detecting_language"
  | "translating_query"
  | "rewriting_query"
  | "retrieving_documents"
  | "building_context"
  | "generating_response"
  | "translating_response"
  | "saving_response";

export interface VoiceTranscriptionResponse {
  transcript: string;
  detected_language: DetectedLanguage;
  duration_hint: number | null;
  detection_metadata: Record<string, unknown>;
  model: string;
  editable: boolean;
}
