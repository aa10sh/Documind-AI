export type DocumentStatus =
  | "uploaded"
  | "processing"
  | "completed"
  | "partially_processed"
  | "failed"
  | "deleted";

export interface DocumentItem {
  id: string;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  sha256_hash: string;
  page_count: number;
  chunk_count: number;
  ocr_pages_processed: number;
  ocr_pages_skipped: number;
  ocr_truncated: boolean;
  status: DocumentStatus;
  attempt_count: number;
  error_message: string | null;
  has_summary_cache: boolean;
  created_at: string;
  updated_at: string;
}

export interface DocumentUploadResponse {
  document: DocumentItem;
  duplicate: boolean;
  message: string;
}

export interface DocumentSummaryResponse {
  document_id: string;
  filename: string;
  summary: string;
  cached: boolean;
  used_map_reduce: boolean;
}

export interface DocumentDeleteResponse {
  document_id: string;
  deleted: boolean;
  storage_cleaned: boolean;
  citations_marked_deleted: number;
  message: string;
}

export interface WorkspaceUsage {
  document_count: number;
  max_docs_per_user: number;
  total_storage_bytes: number;
  max_total_storage_bytes_per_user: number;
  active_processing_jobs: number;
  max_concurrent_processing_jobs_per_user: number;
  chunk_count: number;
  thread_count: number;
  max_threads_per_user: number;
}
