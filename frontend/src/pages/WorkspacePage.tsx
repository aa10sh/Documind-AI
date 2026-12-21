import React, { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, LogOut, Menu, X } from "lucide-react";
import {
  createThread,
  deleteThread,
  listMessages,
  listThreads,
  resetThread,
  sendMessageFallback,
  setThreadDocumentFilters,
  streamMessage,
  updateThread,
} from "../api/chatApi";
import {
  deleteDocument,
  downloadDocument,
  fetchWorkspaceUsage,
  listDocuments,
  retryDocument,
  summarizeDocument,
  uploadDocument,
} from "../api/documentApi";
import { useAuth } from "../context/AuthContext";
import type { LanguageMode } from "../types/auth";
import type { ChatMessage, Citation, StreamStage, ThreadItem } from "../types/chat";
import type {
  DocumentItem,
  DocumentSummaryResponse,
  WorkspaceUsage,
} from "../types/document";
import { ChatComposer } from "../components/chat/ChatComposer";
import { MessageList } from "../components/chat/MessageList";
import { ConfirmDialog } from "../components/common/ConfirmDialog";
import { ErrorBanner } from "../components/common/ErrorBanner";
import { DocumentPanel } from "../components/documents/DocumentPanel";
import { SummaryModal } from "../components/documents/SummaryModal";
import { ColdStartBanner } from "../components/layout/ColdStartBanner";
import { ThreadSidebar } from "../components/threads/ThreadSidebar";

type PendingConfirm =
  | { kind: "reset_thread"; thread: ThreadItem }
  | { kind: "delete_thread"; thread: ThreadItem }
  | { kind: "delete_doc"; doc: DocumentItem }
  | null;

export const WorkspacePage: React.FC = () => {
  const { user, logout, serverWaking } = useAuth();

  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [threads, setThreads] = useState<ThreadItem[]>([]);
  const [maxThreads, setMaxThreads] = useState(3);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [usage, setUsage] = useState<WorkspaceUsage | null>(null);
  const [languageMode, setLanguageMode] = useState<LanguageMode>(
    user?.preferred_language || "auto",
  );

  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [busyDocId, setBusyDocId] = useState<string | null>(null);

  // SSE streaming state
  const [streaming, setStreaming] = useState(false);
  const [progressStage, setProgressStage] = useState<StreamStage | null>(null);
  const [progressMessage, setProgressMessage] = useState("");
  const [streamingText, setStreamingText] = useState("");
  const [streamingCitations, setStreamingCitations] = useState<Citation[]>([]);
  const abortRef = useRef<AbortController | null>(null);

  // Summary modal state
  const [summaryDoc, setSummaryDoc] = useState<DocumentItem | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [summaryData, setSummaryData] = useState<DocumentSummaryResponse | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const [confirmState, setConfirmState] = useState<PendingConfirm>(null);

  const refreshWorkspace = useCallback(async () => {
    const [threadData, docsData, usageData] = await Promise.all([
      listThreads(),
      listDocuments(),
      fetchWorkspaceUsage(),
    ]);
    setThreads(threadData.threads);
    setMaxThreads(threadData.max_threads);
    setDocuments(docsData);
    setUsage(usageData);
    setActiveThreadId((prev) => {
      if (prev && threadData.threads.some((t) => t.id === prev)) return prev;
      return threadData.threads[0]?.id ?? null;
    });
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        await refreshWorkspace();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed loading workspace.");
      }
    })();
  }, [refreshWorkspace]);

  const loadMessagesForThread = useCallback(async (threadId: string | null) => {
    if (!threadId) {
      setMessages([]);
      return;
    }
    try {
      const list = await listMessages(threadId);
      setMessages(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading thread messages.");
    }
  }, []);

  useEffect(() => {
    void loadMessagesForThread(activeThreadId);
  }, [activeThreadId, loadMessagesForThread]);

  useEffect(() => {
    if (!notice) return;
    const id = window.setTimeout(() => setNotice(null), 4000);
    return () => window.clearTimeout(id);
  }, [notice]);

  const activeThread = threads.find((t) => t.id === activeThreadId) ?? null;

  const handleCreateThread = async () => {
    setError(null);
    try {
      const created = await createThread(`Chat ${threads.length + 1}`, languageMode);
      setThreads((prev) => [...prev, created].sort((a, b) => a.slot_number - b.slot_number));
      setActiveThreadId(created.id);
      setSidebarOpen(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create thread.");
    }
  };

  const handleRenameThread = async (threadId: string, title: string) => {
    setError(null);
    try {
      const updated = await updateThread(threadId, { title });
      setThreads((prev) => prev.map((t) => (t.id === threadId ? updated : t)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rename thread.");
    }
  };

  const handleSaveFilters = async (threadId: string, documentIds: string[]) => {
    setError(null);
    try {
      const updated = await setThreadDocumentFilters(threadId, documentIds);
      setThreads((prev) => prev.map((t) => (t.id === threadId ? updated : t)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update document filter.");
    }
  };

  const handleUpload = async (file: File) => {
    setError(null);
    setUploading(true);
    try {
      const res = await uploadDocument(file, true);
      setNotice(res.message);
      await refreshWorkspace();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document upload failed.");
    } finally {
      setUploading(false);
    }
  };

  const handleRetryDoc = async (documentId: string) => {
    setError(null);
    setBusyDocId(documentId);
    try {
      await retryDocument(documentId);
      setNotice("Document re-processed.");
      await refreshWorkspace();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Document retry failed.");
    } finally {
      setBusyDocId(null);
    }
  };

  const handleDownloadDoc = async (documentId: string) => {
    setError(null);
    try {
      await downloadDocument(documentId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Download failed.");
    }
  };

  const openSummary = async (doc: DocumentItem, forceRefresh = false) => {
    setSummaryDoc(doc);
    setSummaryLoading(true);
    setSummaryError(null);
    if (forceRefresh) setSummaryData(null);
    try {
      const data = await summarizeDocument(doc.id, forceRefresh);
      setSummaryData(data);
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : "Summarization failed.");
    } finally {
      setSummaryLoading(false);
    }
  };

  const executeConfirm = async () => {
    if (!confirmState) return;
    const action = confirmState;
    setConfirmState(null);
    setError(null);
    try {
      if (action.kind === "reset_thread") {
        await resetThread(action.thread.id);
        if (action.thread.id === activeThreadId) setMessages([]);
        setNotice("Thread history and checkpoints cleared.");
      } else if (action.kind === "delete_thread") {
        await deleteThread(action.thread.id);
        await refreshWorkspace();
        setNotice("Thread deleted and slot freed.");
      } else if (action.kind === "delete_doc") {
        setBusyDocId(action.doc.id);
        const res = await deleteDocument(action.doc.id);
        setNotice(res.message);
        await refreshWorkspace();
        await loadMessagesForThread(activeThreadId);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusyDocId(null);
    }
  };

  const runSendMessage = async (
    question: string,
    inputType: "text" | "voice",
    existingRequestId?: string,
  ) => {
    if (!activeThreadId || streaming) return;
    setError(null);
    const requestId =
      existingRequestId ||
      (typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `req-${Date.now()}`);

    const optimisticUser: ChatMessage = {
      id: `temp-${requestId}`,
      thread_id: activeThreadId,
      role: "user",
      status: "in_progress",
      client_request_id: requestId,
      input_type: inputType,
      original_language: languageMode === "auto" ? "en" : languageMode,
      content: question,
      citations: [],
      token_count: 0,
      created_at: new Date().toISOString(),
    };
    if (!existingRequestId) {
      setMessages((prev) => [...prev, optimisticUser]);
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);
    setProgressStage("request_received");
    setProgressMessage("Sending query...");
    setStreamingText("");
    setStreamingCitations([]);

    let receivedStreamEvent = false;
    let streamErrored = false;

    try {
      await streamMessage(
        activeThreadId,
        {
          question,
          input_type: inputType,
          language_mode: languageMode,
          client_request_id: requestId,
        },
        {
          onProgress: (stage, msg) => {
            receivedStreamEvent = true;
            setProgressStage(stage);
            setProgressMessage(msg);
          },
          onToken: (piece) => {
            receivedStreamEvent = true;
            setStreamingText((prev) => prev + piece);
          },
          onCitation: (cites) => {
            receivedStreamEvent = true;
            setStreamingCitations(cites);
          },
          onCompleted: () => {
            receivedStreamEvent = true;
          },
          onError: (_code, msg) => {
            receivedStreamEvent = true;
            streamErrored = true;
            setError(msg);
          },
        },
        controller.signal,
      );
    } catch (err) {
      if (controller.signal.aborted) {
        setNotice("Response stopped.");
      } else if (!receivedStreamEvent) {
        // Fallback cleanly to non-streaming REST endpoint if SSE fails before starting.
        try {
          await sendMessageFallback(activeThreadId, {
            question,
            input_type: inputType,
            language_mode: languageMode,
            client_request_id: requestId,
          });
        } catch (fallbackErr) {
          streamErrored = true;
          setError(
            fallbackErr instanceof Error ? fallbackErr.message : "Failed sending message.",
          );
        }
      } else {
        streamErrored = true;
        setError(err instanceof Error ? err.message : "Streaming interrupted.");
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
      setProgressStage(null);
      setProgressMessage("");
      setStreamingText("");
      setStreamingCitations([]);
      if (!streamErrored || activeThreadId) {
        await loadMessagesForThread(activeThreadId);
      }
    }
  };

  return (
    <div className="workspace-shell">
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="icon-btn mobile-menu-btn"
            aria-label="Toggle workspace sidebar"
            onClick={() => setSidebarOpen((prev) => !prev)}
          >
            {sidebarOpen ? <X size={20} /> : <Menu size={20} />}
          </button>
          <BookOpen size={20} className="brand-icon" />
          <span className="brand-name">DocuMind AI</span>
          {activeThread && (
            <span className="active-thread-label">
              #{activeThread.slot_number} {activeThread.title}
            </span>
          )}
        </div>

        <div className="topbar-right">
          <span className="user-pill">{user?.full_name || user?.email}</span>
          <button
            type="button"
            className="btn btn--small btn--ghost"
            onClick={() => void logout()}
          >
            <LogOut size={14} /> Logout
          </button>
        </div>
      </header>

      <ColdStartBanner visible={serverWaking} />

      <div className="workspace-body">
        <aside className={`sidebar ${sidebarOpen ? "is-open" : ""}`}>
          <ThreadSidebar
            threads={threads}
            maxThreads={maxThreads}
            activeThreadId={activeThreadId}
            documents={documents}
            onSelect={(id) => {
              setActiveThreadId(id);
              setSidebarOpen(false);
            }}
            onCreate={() => void handleCreateThread()}
            onRename={handleRenameThread}
            onReset={(thread) => setConfirmState({ kind: "reset_thread", thread })}
            onDelete={(thread) => setConfirmState({ kind: "delete_thread", thread })}
            onSaveFilters={handleSaveFilters}
          />
          <DocumentPanel
            documents={documents}
            usage={usage}
            uploading={uploading}
            busyDocId={busyDocId}
            onUpload={handleUpload}
            onRetry={handleRetryDoc}
            onSummarize={(doc) => void openSummary(doc, false)}
            onDownload={handleDownloadDoc}
            onDelete={(doc) => setConfirmState({ kind: "delete_doc", doc })}
          />
        </aside>

        {sidebarOpen && (
          <div
            className="sidebar-backdrop"
            onClick={() => setSidebarOpen(false)}
            aria-hidden="true"
          />
        )}

        <main className="chat-main">
          {notice && (
            <div className="notice-banner" role="status">
              {notice}
            </div>
          )}
          <ErrorBanner message={error} onDismiss={() => setError(null)} />

          <MessageList
            messages={messages}
            streaming={streaming}
            progressStage={progressStage}
            progressMessage={progressMessage}
            streamingText={streamingText}
            streamingCitations={streamingCitations}
            onRetryFailedMessage={(msg) =>
              void runSendMessage(
                msg.content,
                msg.input_type,
                msg.client_request_id || undefined,
              )
            }
          />

          <ChatComposer
            disabled={!activeThreadId}
            streaming={streaming}
            languageMode={languageMode}
            onLanguageModeChange={setLanguageMode}
            onSend={(q, inputType) => runSendMessage(q, inputType)}
            onStopStream={() => abortRef.current?.abort()}
          />
        </main>
      </div>

      <SummaryModal
        open={summaryDoc !== null}
        filename={summaryDoc?.original_filename || ""}
        loading={summaryLoading}
        summary={summaryData}
        error={summaryError}
        onRefresh={() => {
          if (summaryDoc) void openSummary(summaryDoc, true);
        }}
        onClose={() => {
          setSummaryDoc(null);
          setSummaryData(null);
          setSummaryError(null);
        }}
      />

      <ConfirmDialog
        open={confirmState !== null}
        title={
          confirmState?.kind === "reset_thread"
            ? "Reset conversation?"
            : confirmState?.kind === "delete_thread"
              ? "Delete thread?"
              : "Delete document?"
        }
        description={
          confirmState?.kind === "reset_thread"
            ? `This clears all messages, rolling summary, and LangGraph checkpoints for "${confirmState.thread.title}".`
            : confirmState?.kind === "delete_thread"
              ? `This permanently deletes "${confirmState.thread.title}" and frees slot #${confirmState.thread.slot_number}.`
              : `This deletes "${confirmState?.doc.original_filename}" from storage, chunks, and embeddings. Historical chat messages remain intact with citations marked as removed.`
        }
        confirmLabel={confirmState?.kind === "reset_thread" ? "Reset" : "Delete"}
        destructive
        onConfirm={() => void executeConfirm()}
        onCancel={() => setConfirmState(null)}
      />
    </div>
  );
};
