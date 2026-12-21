import React, { useState } from "react";
import {
  Check,
  Filter,
  MessageSquare,
  Pencil,
  Plus,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import type { ThreadItem } from "../../types/chat";
import type { DocumentItem } from "../../types/document";

interface ThreadSidebarProps {
  threads: ThreadItem[];
  maxThreads: number;
  activeThreadId: string | null;
  documents: DocumentItem[];
  onSelect: (threadId: string) => void;
  onCreate: () => void;
  onRename: (threadId: string, title: string) => Promise<void>;
  onReset: (thread: ThreadItem) => void;
  onDelete: (thread: ThreadItem) => void;
  onSaveFilters: (threadId: string, documentIds: string[]) => Promise<void>;
}

export const ThreadSidebar: React.FC<ThreadSidebarProps> = ({
  threads,
  maxThreads,
  activeThreadId,
  documents,
  onSelect,
  onCreate,
  onRename,
  onReset,
  onDelete,
  onSaveFilters,
}) => {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [filterThreadId, setFilterThreadId] = useState<string | null>(null);

  const canCreate = threads.length < maxThreads;
  const searchableDocs = documents.filter(
    (d) => d.status === "completed" || d.status === "partially_processed",
  );

  const startRename = (thread: ThreadItem) => {
    setEditingId(thread.id);
    setDraftTitle(thread.title);
  };

  const commitRename = async (threadId: string) => {
    const trimmed = draftTitle.trim();
    if (trimmed) await onRename(threadId, trimmed);
    setEditingId(null);
  };

  const toggleDocFilter = async (thread: ThreadItem, docId: string) => {
    const current = new Set(thread.document_ids);
    if (current.has(docId)) {
      current.delete(docId);
    } else {
      current.add(docId);
    }
    await onSaveFilters(thread.id, Array.from(current));
  };

  return (
    <section className="sidebar-section" aria-label="Conversation threads">
      <div className="section-header">
        <span>
          Threads ({threads.length}/{maxThreads})
        </span>
        <button
          type="button"
          className="btn btn--small btn--primary"
          disabled={!canCreate}
          onClick={onCreate}
          title={canCreate ? "Create new thread" : `Maximum ${maxThreads} persistent threads`}
        >
          <Plus size={14} /> New
        </button>
      </div>

      {threads.length === 0 ? (
        <p className="muted-empty">No threads yet. Create one to start chatting.</p>
      ) : (
        <ul className="thread-list">
          {threads.map((thread) => {
            const active = thread.id === activeThreadId;
            const isEditing = editingId === thread.id;
            const showFilter = filterThreadId === thread.id;

            return (
              <li key={thread.id} className={`thread-item ${active ? "is-active" : ""}`}>
                <div className="thread-row">
                  {isEditing ? (
                    <form
                      className="inline-rename"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void commitRename(thread.id);
                      }}
                    >
                      <input
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        maxLength={120}
                        aria-label="Thread title"
                        autoFocus
                      />
                      <button type="submit" className="icon-btn" aria-label="Save title">
                        <Check size={14} />
                      </button>
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label="Cancel rename"
                        onClick={() => setEditingId(null)}
                      >
                        <X size={14} />
                      </button>
                    </form>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="thread-select"
                        onClick={() => onSelect(thread.id)}
                      >
                        <MessageSquare size={14} aria-hidden="true" />
                        <span className="thread-slot">#{thread.slot_number}</span>
                        <span className="thread-title">{thread.title}</span>
                      </button>
                      <div className="thread-actions">
                        <button
                          type="button"
                          className={`icon-btn ${thread.document_ids.length > 0 ? "is-accent" : ""}`}
                          title="Filter shared documents for this thread"
                          aria-label="Filter thread documents"
                          onClick={() =>
                            setFilterThreadId(showFilter ? null : thread.id)
                          }
                        >
                          <Filter size={13} />
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          title="Rename thread"
                          aria-label="Rename thread"
                          onClick={() => startRename(thread)}
                        >
                          <Pencil size={13} />
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          title="Reset thread history"
                          aria-label="Reset thread"
                          onClick={() => onReset(thread)}
                        >
                          <RotateCcw size={13} />
                        </button>
                        <button
                          type="button"
                          className="icon-btn icon-btn--danger"
                          title="Delete thread"
                          aria-label="Delete thread"
                          onClick={() => onDelete(thread)}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </>
                  )}
                </div>

                {thread.document_ids.length > 0 && !showFilter && (
                  <div className="thread-filter-pill">
                    Scoped to {thread.document_ids.length} doc
                    {thread.document_ids.length > 1 ? "s" : ""}
                  </div>
                )}

                {showFilter && (
                  <div className="doc-filter-popover">
                    <div className="doc-filter-head">
                      <span>Shared workspace filter</span>
                      {thread.document_ids.length > 0 && (
                        <button
                          type="button"
                          className="link-btn"
                          onClick={() => void onSaveFilters(thread.id, [])}
                        >
                          Use all
                        </button>
                      )}
                    </div>
                    {searchableDocs.length === 0 ? (
                      <p className="muted-tiny">No processed documents available yet.</p>
                    ) : (
                      searchableDocs.map((doc) => (
                        <label key={doc.id} className="filter-option">
                          <input
                            type="checkbox"
                            checked={thread.document_ids.includes(doc.id)}
                            onChange={() => void toggleDocFilter(thread, doc.id)}
                          />
                          <span className="truncate">{doc.original_filename}</span>
                        </label>
                      ))
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
};
