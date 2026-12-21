import React, { useState } from "react";
import { ChevronDown, ChevronRight, FileWarning, FileText } from "lucide-react";
import type { Citation } from "../../types/chat";

export const CitationList: React.FC<{ citations: Citation[] }> = ({ citations }) => {
  const [expanded, setExpanded] = useState(false);

  if (!citations || citations.length === 0) return null;

  return (
    <div className="citations-wrap">
      <button
        type="button"
        className="citations-toggle"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
      >
        {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        <span>
          {citations.length} source{citations.length > 1 ? "s" : ""}
        </span>
      </button>

      {expanded && (
        <ul className="citations-list">
          {citations.map((cite, idx) => (
            <li
              key={`${cite.document_id}-${cite.page_number ?? "x"}-${idx}`}
              className={`citation-chip ${cite.document_deleted ? "is-deleted" : ""}`}
            >
              {cite.document_deleted ? (
                <FileWarning size={12} aria-hidden="true" />
              ) : (
                <FileText size={12} aria-hidden="true" />
              )}
              <span>{cite.filename}</span>
              {cite.page_number !== null && (
                <span className="cite-page">p. {cite.page_number}</span>
              )}
              {typeof cite.score === "number" && (
                <span className="cite-score">{Math.round(cite.score * 100)}%</span>
              )}
              {cite.document_deleted && (
                <span className="cite-removed">Source removed</span>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};
