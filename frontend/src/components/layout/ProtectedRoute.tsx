import React from "react";
import { Navigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useAuth } from "../../context/AuthContext";

export const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, loading, serverWaking } = useAuth();

  if (loading) {
    return (
      <div className="centered-screen">
        <Loader2 className="spin" size={28} />
        <p>{serverWaking ? "Waking up DocuMind server (free tier may take 20–50s)..." : "Loading workspace..."}</p>
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
};
