import React from "react";
import { AlertCircle, X } from "lucide-react";

interface ErrorBannerProps {
  message: string | null;
  onDismiss?: () => void;
}

export const ErrorBanner: React.FC<ErrorBannerProps> = ({ message, onDismiss }) => {
  if (!message) return null;
  return (
    <div className="error-banner" role="alert">
      <AlertCircle size={16} aria-hidden="true" />
      <span>{message}</span>
      {onDismiss && (
        <button
          type="button"
          className="icon-btn"
          aria-label="Dismiss error"
          onClick={onDismiss}
        >
          <X size={14} />
        </button>
      )}
    </div>
  );
};
