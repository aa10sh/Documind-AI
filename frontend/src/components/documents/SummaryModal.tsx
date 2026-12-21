import React from "react";
import { Loader2, RefreshCw, X } from "lucide-react";
import type { DocumentSummaryResponse } from "../../types/document";

interface SummaryModalProps {
  open: boolean;
  filename: string;
  loading: boolean;
  summary: DocumentSummaryResponse | null;
  error: string | null;
  onRefresh: () => void;
  onClose: () => void;
}

export const SummaryModal: React.FC<SummaryModalProps> = ({
  open,
  filename,
  loading,
  summary,
  error,
  onRefresh,
  onClose,
}) => {
  if (!open) return null;
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="summary-title">
      <div className="modal-card modal-card--lg">
        <div className="modal-header">
          <div>
            <h3 id="summary-title" className="modal-title">
              Summary — {filename}
            </h3>
            {summary && (
              <span className="muted-tiny">
                {summary.cached ? "Cached summary" : "Freshly generated"}
                {summary.used_map_reduce ? " · Map-Reduce" : ""}
              </span>
            )}
          </div>
          <div className="modal-header-actions">
            {summary && (
              <button
                type="button"
                className="btn btn--small btn--ghost"
                disabled={loading}
                onClick={onRefresh}
              >
                <RefreshCw size={13} /> Regenerate
              </button>
            )}
            <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
              <X size={18} />
            </button>
          </div>
        </div>
        <div className="summary-content">
          {loading && (
            <div className="inline-loading">
              <Loader2 className="spin" size={18} /> Generating summary...
            </div>
          )}
          {!loading && error && <p className="doc-error">{error}</p>}
          {!loading && !error && summary && (
            <p className="pre-wrap">{summary.summary}</p>
          )}
        </div>
      </div>
    </div>
  );
};
