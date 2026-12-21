import React, { useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  FileText,
  RefreshCw,
  Sparkles,
  Trash2,
  UploadCloud,
} from "lucide-react";
import type { DocumentItem, WorkspaceUsage } from "../../types/document";

interface DocumentPanelProps {
  documents: DocumentItem[];
  usage: WorkspaceUsage | null;
  uploading: boolean;
  busyDocId: string | null;
  onUpload: (file: File) => Promise<void>;
  onRetry: (documentId: string) => Promise<void>;
  onSummarize: (doc: DocumentItem) => void;
  onDownload: (documentId: string) => Promise<void>;
  onDelete: (doc: DocumentItem) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const STATUS_LABEL: Record<string, string> = {
  uploaded: "Uploaded",
  processing: "Processing",
  completed: "Ready",
  partially_processed: "Partial OCR",
  failed: "Failed",
  deleted: "Deleted",
};

export const DocumentPanel: React.FC<DocumentPanelProps> = ({
  documents,
  usage,
  uploading,
  busyDocId,
  onUpload,
  onRetry,
  onSummarize,
  onDownload,
  onDelete,
}) => {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);

  const handleFiles = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    await onUpload(file);
    if (inputRef.current) inputRef.current.value = "";
  };

  const storagePercent = usage
    ? Math.min(
        100,
        Math.round(
          (usage.total_storage_bytes / Math.max(1, usage.max_total_storage_bytes_per_user)) *
            100,
        ),
      )
    : 0;

  return (
    <section className="sidebar-section" aria-label="Shared document workspace">
      <div className="section-header">
        <span>
          Documents ({documents.length}
          {usage ? `/${usage.max_docs_per_user}` : ""})
        </span>
      </div>

      <div
        className={`dropzone ${dragging ? "is-dragging" : ""} ${uploading ? "is-busy" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void handleFiles(e.dataTransfer.files);
        }}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
        }}
        aria-label="Upload PDF, DOCX, or TXT document"
      >
        <input
          ref={inputRef}
          type="file"
          accept=".pdf,.docx,.txt"
          className="sr-only"
          onChange={(e) => void handleFiles(e.target.files)}
        />
        <UploadCloud size={20} aria-hidden="true" />
        <span>{uploading ? "Uploading & processing..." : "Drop PDF / DOCX / TXT or click"}</span>
        <small>Shared across all 3 threads · Max 10 MB</small>
      </div>

      {usage && (
        <div className="usage-bar-box">
          <div className="usage-meta">
            <span>Storage</span>
            <span>
              {formatBytes(usage.total_storage_bytes)} /{" "}
              {formatBytes(usage.max_total_storage_bytes_per_user)}
            </span>
          </div>
          <div className="usage-track">
            <div className="usage-fill" style={{ width: `${storagePercent}%` }} />
          </div>
        </div>
      )}

      {documents.length === 0 ? (
        <p className="muted-empty">Upload a document to unlock grounded Q&A.</p>
      ) : (
        <ul className="doc-list">
          {documents.map((doc) => {
            const isBusy = busyDocId === doc.id;
            const canSummarize =
              doc.status === "completed" || doc.status === "partially_processed";
            const canRetry =
              doc.status === "uploaded" ||
              doc.status === "failed" ||
              doc.status === "partially_processed";

            return (
              <li key={doc.id} className="doc-item">
                <div className="doc-top">
                  <FileText size={14} className="doc-icon" aria-hidden="true" />
                  <span className="doc-name" title={doc.original_filename}>
                    {doc.original_filename}
                  </span>
                  <span className={`badge badge--${doc.status}`}>
                    {STATUS_LABEL[doc.status] || doc.status}
                  </span>
                </div>

                <div className="doc-meta">
                  <span>{formatBytes(doc.file_size_bytes)}</span>
                  {doc.page_count > 0 && <span>{doc.page_count}p</span>}
                  {doc.chunk_count > 0 && (
                    <span>
                      {doc.chunk_count} chunk{doc.chunk_count === 1 ? "" : "s"}
                    </span>
                  )}
                </div>

                {doc.status === "partially_processed" && (
                  <div className="doc-warning" role="status">
                    <AlertTriangle size={12} aria-hidden="true" />
                    <span>
                      OCR limit: {doc.ocr_pages_processed} OCR page(s) processed,{" "}
                      {doc.ocr_pages_skipped} skipped.
                    </span>
                  </div>
                )}

                {doc.status === "failed" && doc.error_message && (
                  <p className="doc-error">{doc.error_message}</p>
                )}

                <div className="doc-actions">
                  {canSummarize && (
                    <button
                      type="button"
                      className="chip-btn"
                      disabled={isBusy}
                      onClick={() => onSummarize(doc)}
                    >
                      <Sparkles size={12} /> Summary
                    </button>
                  )}
                  {canRetry && (
                    <button
                      type="button"
                      className="chip-btn"
                      disabled={isBusy}
                      onClick={() => void onRetry(doc.id)}
                    >
                      <RefreshCw size={12} /> Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="icon-btn"
                    title="Download original file"
                    aria-label={`Download ${doc.original_filename}`}
                    onClick={() => void onDownload(doc.id)}
                  >
                    <Download size={13} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn icon-btn--danger"
                    title="Delete document"
                    aria-label={`Delete ${doc.original_filename}`}
                    disabled={isBusy}
                    onClick={() => onDelete(doc)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
};
