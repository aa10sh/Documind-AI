import React from "react";
import { Loader2 } from "lucide-react";

export const ColdStartBanner: React.FC<{ visible: boolean }> = ({ visible }) => {
  if (!visible) return null;
  return (
    <div className="cold-start-banner" role="status">
      <Loader2 className="spin" size={14} aria-hidden="true" />
      <span>Server is waking up (free tier cold start can take 20–50 seconds)...</span>
    </div>
  );
};
