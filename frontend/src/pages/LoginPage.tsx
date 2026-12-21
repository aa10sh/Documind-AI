import React, { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { BookOpen, Loader2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ErrorBanner } from "../components/common/ErrorBanner";
import { ColdStartBanner } from "../components/layout/ColdStartBanner";

export const LoginPage: React.FC = () => {
  const { user, login, serverWaking } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (user) return <Navigate to="/app" replace />;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email, password);
      navigate("/app", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <BookOpen size={26} />
          <h1>DocuMind AI</h1>
        </div>
        <p className="auth-subtitle">
          Multilingual Agentic RAG workspace for English, Hindi &amp; Hinglish documents.
        </p>

        <ColdStartBanner visible={serverWaking} />
        <ErrorBanner message={error} onDismiss={() => setError(null)} />

        <form className="auth-form" onSubmit={(e) => void handleSubmit(e)}>
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
            />
          </label>
          <button type="submit" className="btn btn--primary btn--full" disabled={submitting}>
            {submitting ? (
              <>
                <Loader2 className="spin" size={16} /> Signing in...
              </>
            ) : (
              "Sign in"
            )}
          </button>
        </form>

        <p className="auth-switch">
          New to DocuMind? <Link to="/register">Create an account</Link>
        </p>
      </div>
    </main>
  );
};
