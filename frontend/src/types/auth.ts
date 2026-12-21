export type LanguageMode = "auto" | "en" | "hi" | "mixed_hi_en";
export type DetectedLanguage = "en" | "hi" | "mixed_hi_en";

export interface User {
  id: string;
  email: string;
  full_name: string;
  preferred_language: LanguageMode;
  created_at: string;
}

export interface AuthResponse {
  user: User;
  csrf_token: string;
}

export interface ApiErrorBody {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
  };
  request_id?: string;
}
