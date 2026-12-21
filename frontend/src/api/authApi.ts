import type { AuthResponse, LanguageMode, User } from "../types/auth";
import { apiRequest, setCsrfToken } from "./client";

export async function registerUser(payload: {
  email: string;
  password: string;
  full_name: string;
  preferred_language: LanguageMode;
}): Promise<User> {
  const data = await apiRequest<AuthResponse>("/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
    skipCsrf: true,
    skipUnauthorizedRedirect: true,
  });
  setCsrfToken(data.csrf_token);
  return data.user;
}

export async function loginUser(payload: {
  email: string;
  password: string;
}): Promise<User> {
  const data = await apiRequest<AuthResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
    skipCsrf: true,
    skipUnauthorizedRedirect: true,
  });
  setCsrfToken(data.csrf_token);
  return data.user;
}

export async function fetchCurrentUser(): Promise<User> {
  return apiRequest<User>("/auth/me", {
    skipUnauthorizedRedirect: true,
  });
}

export async function refreshCsrfToken(): Promise<string> {
  const data = await apiRequest<{ csrf_token: string }>("/auth/csrf", {
    skipUnauthorizedRedirect: true,
  });
  setCsrfToken(data.csrf_token);
  return data.csrf_token;
}

export async function logoutUser(): Promise<void> {
  await apiRequest<{ message: string }>("/auth/logout", {
    method: "POST",
  });
  setCsrfToken(null);
}
