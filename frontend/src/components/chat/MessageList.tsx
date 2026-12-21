import React, { useEffect, useRef } from "react";
import { Loader2, Mic, RefreshCw } from "lucide-react";
import type { DetectedLanguage } from "../../types/auth";
import type { ChatMessage, Citation, StreamStage } from "../../types/chat";
import { CitationList } from "./CitationList";

interface MessageListProps {
  messages: ChatMessage[];
  streaming: boolean;
  progressStage: StreamStage | null;
  progressMessage: string;
  streamingText: string;
  streamingCitations: Citation[];
  onRetryFailedMessage: (msg: ChatMessage) => void;
}

const LANG_LABEL: Record<DetectedLanguage, string> = {
  en: "EN",
  hi: "HI",
  mixed_hi_en: "Hinglish",
};

const formatMessageTime = (iso: string): string => {
  const hasTz = /[zZ]|[+-]\d{2}:\d{2}$/.test(iso);
  const parsed = new Date(hasTz ? iso : `${iso}Z`);
  return parsed.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
};

export const MessageList: React.FC<MessageListProps> = ({
  messages,
  streaming,
  progressStage,
  progressMessage,
  streamingText,
  streamingCitations,
  onRetryFailedMessage,
}) => {
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streamingText, progressStage]);

  return (
    <div className="message-list" role="log" aria-live="polite">
      {messages.length === 0 && !streaming && (
        <div className="empty-chat">
          <h2>Ask anything about your documents</h2>
          <p>
            Upload PDF, DOCX, or TXT files in the shared workspace, then ask in{" "}
            <strong>English</strong>, <strong>Hindi</strong>, or{" "}
            <strong>Hinglish</strong> — by typing or voice.
          </p>
        </div>
      )}

      {messages.map((msg) => {
        const isUser = msg.role === "user";
        const isRetryable =
          isUser && (msg.status === "failed" || msg.status === "interrupted");

        return (
          <article
            key={msg.id}
            className={`msg ${isUser ? "msg--user" : "msg--assistant"}`}
          >
            <div className="msg-meta">
              <span className="msg-role">{isUser ? "You" : "DocuMind AI"}</span>
              {isUser && msg.input_type === "voice" && (
                <span className="meta-pill" title="Submitted via voice transcription">
                  <Mic size={10} /> Voice
                </span>
              )}
              <span className="meta-pill">
                {LANG_LABEL[msg.original_language] || msg.original_language}
              </span>
              {msg.status !== "completed" && (
                <span className={`meta-pill meta-pill--${msg.status}`}>
                  {msg.status}
                </span>
              )}
              <span className="msg-time">
                {formatMessageTime(msg.created_at)}
              </span>
            </div>

            <div className="msg-content pre-wrap">{msg.content}</div>

            {!isUser && <CitationList citations={msg.citations} />}

            {isRetryable && (
              <button
                type="button"
                className="chip-btn mt-1"
                disabled={streaming}
                onClick={() => onRetryFailedMessage(msg)}
              >
                <RefreshCw size={12} /> Retry
              </button>
            )}
          </article>
        );
      })}

      {streaming && (
        <article className="msg msg--assistant msg--streaming">
          <div className="msg-meta">
            <span className="msg-role">DocuMind AI</span>
            {progressStage && (
              <span className="progress-pill">
                <Loader2 className="spin" size={11} />
                {progressMessage}
              </span>
            )}
          </div>
          {streamingText ? (
            <div className="msg-content pre-wrap">{streamingText}</div>
          ) : (
            <div className="muted-tiny">
              {progressStage === "translating_response"
                ? "Translating grounded answer into Hindi (preserving citations & tech terms)..."
                : "Working through RAG pipeline..."}
            </div>
          )}
          <CitationList citations={streamingCitations} />
        </article>
      )}

      <div ref={bottomRef} />
    </div>
  );
};
