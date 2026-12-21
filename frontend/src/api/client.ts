import type { ApiErrorBody } from "../types/auth";

export const API_BASE_URL =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ||
  "/api/v1";

// CSRF synchronizer token lives strictly in memory (never localStorage or sessionStorage).
let inMemoryCsrfToken: string | null = null;
let onUnauthorizedHandler: (() => void) | null = null;
let onColdStartHandler: ((slow: boolean) => void) | null = null;

export function setCsrfToken(token: string | null): void {
  inMemoryCsrfToken = token;
}

export function getCsrfToken(): string | null {
  return inMemoryCsrfToken;
}

export function registerUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorizedHandler = fn;
}

export function registerColdStartHandler(fn: ((slow: boolean) => void) | null): void {
  onColdStartHandler = fn;
}

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export async function parseErrorResponse(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as ApiErrorBody;
    return new ApiError(
      res.status,
      body.error?.code || "request_failed",
      body.error?.message || `Request failed with status ${res.status}.`,
      body.error?.details || {},
    );
  } catch {
    return new ApiError(
      res.status,
      "request_failed",
      res.statusText || `Request failed with status ${res.status}.`,
    );
  }
}

interface RequestOptions extends RequestInit {
  skipCsrf?: boolean;
  skipUnauthorizedRedirect?: boolean;
  timeoutMs?: number;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const {
    skipCsrf = false,
    skipUnauthorizedRedirect = false,
    timeoutMs = 60000,
    headers,
    method = "GET",
    ...rest
  } = options;

  const upperMethod = method.toUpperCase();
  const isMutation = !["GET", "HEAD", "OPTIONS"].includes(upperMethod);

  const mergedHeaders = new Headers(headers);
  if (isMutation && !skipCsrf && inMemoryCsrfToken) {
    mergedHeaders.set("X-CSRF-Token", inMemoryCsrfToken);
  }
  if (
    rest.body &&
    !(rest.body instanceof FormData) &&
    !mergedHeaders.has("Content-Type")
  ) {
    mergedHeaders.set("Content-Type", "application/json");
  }

  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);
  const coldStartTimer = window.setTimeout(() => onColdStartHandler?.(true), 3000);

  if (rest.signal) {
    rest.signal.addEventListener("abort", () => controller.abort(), { once: true });
  }

  try {
    const res = await fetch(`${API_BASE_URL}${path}`, {
      ...rest,
      method: upperMethod,
      headers: mergedHeaders,
      credentials: "include", // sends HttpOnly SameSite=Lax cookie automatically
      signal: controller.signal,
    });

    if (res.status === 401 && !skipUnauthorizedRedirect) {
      inMemoryCsrfToken = null;
      onUnauthorizedHandler?.();
    }

    if (!res.ok) {
      throw await parseErrorResponse(res);
    }

    if (res.status === 204) {
      return undefined as T;
    }
    return (await res.json()) as T;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new ApiError(0, "timeout", "Request timed out or was cancelled.");
    }
    throw new ApiError(
      0,
      "network_error",
      "Could not reach DocuMind server. Please check your connection.",
    );
  } finally {
    window.clearTimeout(timeoutId);
    window.clearTimeout(coldStartTimer);
    onColdStartHandler?.(false);
  }
}

export async function apiDownloadBlob(path: string): Promise<{ blob: Blob; filename: string }> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: "GET",
    credentials: "include",
  });
  if (res.status === 401) {
    inMemoryCsrfToken = null;
    onUnauthorizedHandler?.();
  }
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  const disp = res.headers.get("Content-Disposition") || "";
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(disp);
  const plainMatch = /filename="?([^";]+)"?/i.exec(disp);
  const filename = utf8Match
    ? decodeURIComponent(utf8Match[1])
    : plainMatch
      ? plainMatch[1]
      : "document";
  const blob = await res.blob();
  return { blob, filename };
}
