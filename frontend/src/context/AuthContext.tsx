import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
  fetchCurrentUser,
  loginUser,
  logoutUser,
  refreshCsrfToken,
  registerUser,
} from "../api/authApi";
import {
  registerColdStartHandler,
  registerUnauthorizedHandler,
  setCsrfToken,
} from "../api/client";
import type { LanguageMode, User } from "../types/auth";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  serverWaking: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    preferred_language: LanguageMode;
  }) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [serverWaking, setServerWaking] = useState(false);

  const clearSession = useCallback(() => {
    setCsrfToken(null);
    setUser(null);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(clearSession);
    registerColdStartHandler(setServerWaking);

    let active = true;
    (async () => {
      try {
        const current = await fetchCurrentUser();
        await refreshCsrfToken();
        if (active) setUser(current);
      } catch {
        if (active) clearSession();
      } finally {
        if (active) setLoading(false);
      }
    })();

    return () => {
      active = false;
      registerUnauthorizedHandler(null);
      registerColdStartHandler(null);
    };
  }, [clearSession]);

  const login = useCallback(async (email: string, password: string) => {
    const loggedIn = await loginUser({ email, password });
    setUser(loggedIn);
  }, []);

  const register = useCallback(
    async (payload: {
      email: string;
      password: string;
      full_name: string;
      preferred_language: LanguageMode;
    }) => {
      const created = await registerUser(payload);
      setUser(created);
    },
    [],
  );

  const logout = useCallback(async () => {
    try {
      await logoutUser();
    } finally {
      clearSession();
    }
  }, [clearSession]);

  return (
    <AuthContext.Provider value={{ user, loading, serverWaking, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
