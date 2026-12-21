import { useCallback, useEffect, useRef, useState } from "react";

interface RecordedAudio {
  blob: Blob;
  filename: string;
}

const MIME_CANDIDATES: Array<{ mime: string; ext: string }> = [
  { mime: "audio/webm;codecs=opus", ext: "webm" },
  { mime: "audio/webm", ext: "webm" },
  { mime: "audio/ogg;codecs=opus", ext: "ogg" },
  { mime: "audio/mp4", ext: "m4a" },
];

function pickSupportedMime(): { mime: string; ext: string } | null {
  if (typeof MediaRecorder === "undefined") return null;
  for (const candidate of MIME_CANDIDATES) {
    if (MediaRecorder.isTypeSupported(candidate.mime)) return candidate;
  }
  return { mime: "", ext: "webm" };
}

export function useVoiceRecorder() {
  const [recording, setRecording] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const timerRef = useRef<number | null>(null);
  const resolverRef = useRef<((audio: RecordedAudio | null) => void) | null>(null);
  const extRef = useRef<string>("webm");

  const cleanupTracks = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    recorderRef.current = null;
    setRecording(false);
  }, []);

  useEffect(() => cleanupTracks, [cleanupTracks]);

  const start = useCallback(async () => {
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Audio recording is not supported in this browser. Try Chrome, Edge, or Firefox.");
      return;
    }

    const supported = pickSupportedMime();
    if (!supported) {
      setError("No supported audio recording format is available in this browser.");
      return;
    }
    extRef.current = supported.ext;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const recorder = supported.mime
        ? new MediaRecorder(stream, { mimeType: supported.mime })
        : new MediaRecorder(stream);

      chunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onerror = () => {
        setError("Microphone recording encountered an error.");
        cleanupTracks();
        resolverRef.current?.(null);
        resolverRef.current = null;
      };
      recorder.onstop = () => {
        const mimeType = recorder.mimeType || supported.mime || "audio/webm";
        const blob = new Blob(chunksRef.current, { type: mimeType });
        chunksRef.current = [];
        cleanupTracks();
        const resolve = resolverRef.current;
        resolverRef.current = null;
        if (resolve) {
          resolve(blob.size > 0 ? { blob, filename: `voice_query.${extRef.current}` } : null);
        }
      };

      recorderRef.current = recorder;
      recorder.start();
      setElapsedSeconds(0);
      setRecording(true);
      timerRef.current = window.setInterval(() => {
        setElapsedSeconds((prev) => prev + 1);
      }, 1000);
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        setError("Microphone permission denied. Please allow microphone access to record.");
      } else if (name === "NotFoundError") {
        setError("No microphone device found.");
      } else {
        setError("Could not start microphone recording.");
      }
      cleanupTracks();
    }
  }, [cleanupTracks]);

  const stop = useCallback((): Promise<RecordedAudio | null> => {
    return new Promise((resolve) => {
      const recorder = recorderRef.current;
      if (!recorder || recorder.state === "inactive") {
        cleanupTracks();
        resolve(null);
        return;
      }
      resolverRef.current = resolve;
      recorder.stop();
    });
  }, [cleanupTracks]);

  const cancel = useCallback(() => {
    resolverRef.current = null;
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    } else {
      cleanupTracks();
    }
  }, [cleanupTracks]);

  return {
    recording,
    elapsedSeconds,
    error,
    clearError: () => setError(null),
    start,
    stop,
    cancel,
  };
}
