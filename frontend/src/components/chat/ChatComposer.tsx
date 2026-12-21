import React, { useState } from "react";
import { Loader2, Mic, Send, Square, X } from "lucide-react";
import type { DetectedLanguage, LanguageMode } from "../../types/auth";
import { transcribeVoice } from "../../api/chatApi";
import { useVoiceRecorder } from "../../hooks/useVoiceRecorder";
import { ErrorBanner } from "../common/ErrorBanner";

interface ChatComposerProps {
  disabled: boolean;
  streaming: boolean;
  languageMode: LanguageMode;
  onLanguageModeChange: (mode: LanguageMode) => void;
  onSend: (text: string, inputType: "text" | "voice") => Promise<void>;
  onStopStream: () => void;
}

const LANG_BADGE: Record<DetectedLanguage, string> = {
  en: "English",
  hi: "Hindi",
  mixed_hi_en: "Hinglish",
};

export const ChatComposer: React.FC<ChatComposerProps> = ({
  disabled,
  streaming,
  languageMode,
  onLanguageModeChange,
  onSend,
  onStopStream,
}) => {
  const [text, setText] = useState("");
  const [transcribing, setTranscribing] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [pendingTranscript, setPendingTranscript] = useState<{
    text: string;
    detectedLanguage: DetectedLanguage;
    durationHint: number | null;
  } | null>(null);

  const recorder = useVoiceRecorder();

  const handleSubmitText = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const cleaned = text.trim();
    if (!cleaned || disabled || streaming) return;
    setText("");
    await onSend(cleaned, "text");
  };

  const handleMicToggle = async () => {
    setVoiceError(null);
    recorder.clearError();
    if (recorder.recording) {
      const audio = await recorder.stop();
      if (!audio) return;
      setTranscribing(true);
      try {
        const result = await transcribeVoice(audio.blob, audio.filename, languageMode);
        // Never auto-submit: place transcript into editable confirmation box first.
        setPendingTranscript({
          text: result.transcript,
          detectedLanguage: result.detected_language,
          durationHint: result.duration_hint,
        });
      } catch (err) {
        setVoiceError(
          err instanceof Error ? err.message : "Voice transcription failed.",
        );
      } finally {
        setTranscribing(false);
      }
    } else {
      await recorder.start();
    }
  };

  const handleSendTranscript = async () => {
    if (!pendingTranscript) return;
    const edited = pendingTranscript.text.trim();
    if (!edited || disabled || streaming) return;
    setPendingTranscript(null);
    await onSend(edited, "voice");
  };

  return (
    <div className="composer-shell">
      <ErrorBanner
        message={recorder.error || voiceError}
        onDismiss={() => {
          recorder.clearError();
          setVoiceError(null);
        }}
      />

      {pendingTranscript && (
        <div className="transcript-review" role="region" aria-label="Review voice transcript">
          <div className="transcript-head">
            <span className="badge badge--completed">
              {LANG_BADGE[pendingTranscript.detectedLanguage] ||
                pendingTranscript.detectedLanguage}
            </span>
            {pendingTranscript.durationHint !== null && (
              <span className="muted-tiny">{pendingTranscript.durationHint}s</span>
            )}
            <span className="muted-tiny">Review & edit before sending</span>
            <button
              type="button"
              className="icon-btn ml-auto"
              aria-label="Discard transcript"
              onClick={() => setPendingTranscript(null)}
            >
              <X size={14} />
            </button>
          </div>
          <textarea
            value={pendingTranscript.text}
            onChange={(e) =>
              setPendingTranscript({ ...pendingTranscript, text: e.target.value })
            }
            rows={2}
            aria-label="Editable voice transcription"
          />
          <div className="transcript-actions">
            <button
              type="button"
              className="btn btn--small btn--ghost"
              onClick={() => setPendingTranscript(null)}
            >
              Discard
            </button>
            <button
              type="button"
              className="btn btn--small btn--primary"
              disabled={!pendingTranscript.text.trim() || disabled || streaming}
              onClick={() => void handleSendTranscript()}
            >
              <Send size={13} /> Send voice query
            </button>
          </div>
        </div>
      )}

      <form className="composer-bar" onSubmit={(e) => void handleSubmitText(e)}>
        <select
          className="lang-select"
          value={languageMode}
          onChange={(e) => onLanguageModeChange(e.target.value as LanguageMode)}
          aria-label="Query language"
          disabled={streaming}
        >
          <option value="auto">Auto (EN/HI/Hinglish)</option>
          <option value="en">English</option>
          <option value="hi">Hindi</option>
          <option value="mixed_hi_en">Hinglish</option>
        </select>

        <textarea
          className="composer-input"
          placeholder={
            disabled
              ? "Select or create a thread to start chatting..."
              : "Ask in English, Hindi, or Hinglish... (Enter to send)"
          }
          value={text}
          disabled={disabled || streaming}
          rows={1}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void handleSubmitText();
            }
          }}
        />

        <button
          type="button"
          className={`btn btn--icon ${recorder.recording ? "btn--recording" : "btn--ghost"}`}
          disabled={disabled || streaming || transcribing}
          onClick={() => void handleMicToggle()}
          title={recorder.recording ? "Stop recording & transcribe" : "Record voice query"}
          aria-label={recorder.recording ? "Stop recording" : "Start voice recording"}
        >
          {transcribing ? (
            <Loader2 className="spin" size={18} />
          ) : recorder.recording ? (
            <span className="rec-label">
              <Square size={12} fill="currentColor" /> {recorder.elapsedSeconds}s
            </span>
          ) : (
            <Mic size={18} />
          )}
        </button>

        {streaming ? (
          <button
            type="button"
            className="btn btn--danger btn--icon"
            onClick={onStopStream}
            title="Stop generating"
            aria-label="Stop response"
          >
            <Square size={15} fill="currentColor" />
          </button>
        ) : (
          <button
            type="submit"
            className="btn btn--primary btn--icon"
            disabled={disabled || !text.trim()}
            title="Send message"
            aria-label="Send message"
          >
            <Send size={17} />
          </button>
        )}
      </form>
    </div>
  );
};
