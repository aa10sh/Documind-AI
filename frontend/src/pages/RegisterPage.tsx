import React, { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { BookOpen, Loader2 } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import type { LanguageMode } from "../types/auth";
import { ErrorBanner } from "../components/common/ErrorBanner";
import { ColdStartBanner } from "../components/layout/ColdStartBanner";

export const RegisterPage: React.FC = () => {
  const { user, register, serverWaking } = useAuth();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [preferredLanguage, setPreferredLanguage] = useState<LanguageMode>("auto");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (user) return <Navigate to="/app" replace />;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await register({
        email,
        password,
        full_name: fullName,
        preferred_language: preferredLanguage,
      });
      navigate("/app", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <BookOpen size={26} />
          <h1>Create account</h1>
        </div>
        <p className="auth-subtitle">
          Private workspace with 3 persistent chat threads &amp; shared documents.
        </p>

        <ColdStartBanner visible={serverWaking} />
        <ErrorBanner message={error} onDismiss={() => setError(null)} />

        <form className="auth-form" onSubmit={(e) => void handleSubmit(e)}>
          <label>
            Full name
            <input
              type="text"
              autoComplete="name"
              maxLength={120}
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Adarsh Singh"
            />
          </label>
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
            Password (min 8 chars)
            <input
              type="password"
              autoComplete="new-password"
              minLength={8}
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Create a strong password"
            />
          </label>
          <label>
            Preferred language
            <select
              value={preferredLanguage}
              onChange={(e) => setPreferredLanguage(e.target.value as LanguageMode)}
            >
              <option value="auto">Auto (English / Hindi / Hinglish)</option>
              <option value="en">English</option>
              <option value="hi">Hindi</option>
              <option value="mixed_hi_en">Hinglish</option>
            </select>
          </label>
          <button type="submit" className="btn btn--primary btn--full" disabled={submitting}>
            {submitting ? (
              <>
                <Loader2 className="spin" size={16} /> Creating workspace...
              </>
            ) : (
              "Create account"
            )}
          </button>
        </form>

        <p className="auth-switch">
          Already have an account? <Link to="/login">Sign in</Link>
        </p>
      </div>
    </main>
  );
};
