/* Cliente HTTP único para /api/v1/* con refresh proactivo y reactivo único (AGENTS.md §14 y §15) */
import {
  clearSessionToken,
  getAccessToken,
  needsProactiveRefresh,
  setSessionToken,
} from "../auth/tokenStore";
import type { TokenSession } from "../types/api";
import { ApiClientError, parseApiError } from "./errors";

type SessionExpiredListener = () => void;

let inflightRefresh: Promise<TokenSession | null> | null = null;
let onSessionExpiredListener: SessionExpiredListener | null = null;

export function registerSessionExpiredHandler(listener: SessionExpiredListener | null): void {
  onSessionExpiredListener = listener;
}

async function readJsonSafe(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) {
    return null;
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

export async function refreshAccessToken(): Promise<TokenSession | null> {
  if (inflightRefresh) {
    return inflightRefresh;
  }

  inflightRefresh = (async () => {
    try {
      const response = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        credentials: "include",
        headers: {
          Accept: "application/json",
        },
      });
      if (!response.ok) {
        clearSessionToken();
        return null;
      }
      const data = (await readJsonSafe(response)) as TokenSession | null;
      if (!data || typeof data.access_token !== "string") {
        clearSessionToken();
        return null;
      }
      setSessionToken(data.access_token, data.expires_at);
      return data;
    } catch {
      return null;
    } finally {
      inflightRefresh = null;
    }
  })();

  return inflightRefresh;
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  skipAuthRefresh?: boolean;
  headers?: Record<string, string>;
}

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const isAuthEndpoint =
    path.startsWith("/api/v1/auth/login") ||
    path.startsWith("/api/v1/auth/register") ||
    path.startsWith("/api/v1/auth/refresh") ||
    path.startsWith("/api/v1/auth/logout");

  // Refresh proactivo si exp - now < 60s (§14)
  if (!options.skipAuthRefresh && !isAuthEndpoint && needsProactiveRefresh()) {
    await refreshAccessToken();
  }

  const execute = async (): Promise<Response> => {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(options.headers ?? {}),
    };
    const token = getAccessToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    let bodyPayload: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      bodyPayload = JSON.stringify(options.body);
    }

    return fetch(path, {
      method: options.method ?? "GET",
      credentials: "include",
      headers,
      body: bodyPayload,
      signal: options.signal,
    });
  };

  let response: Response;
  try {
    response = await execute();
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw parseApiError(null, 0);
  }

  // Refresh reactivo único ante 401 (§14): máximo 1 reintento
  if (response.status === 401 && !options.skipAuthRefresh && !isAuthEndpoint) {
    const refreshed = await refreshAccessToken();
    if (refreshed) {
      response = await execute();
    } else {
      clearSessionToken();
      onSessionExpiredListener?.();
      const errBody = await readJsonSafe(response);
      throw parseApiError(errBody, 401);
    }
  }

  const payload = await readJsonSafe(response);
  if (!response.ok) {
    if (response.status === 401 && !isAuthEndpoint) {
      clearSessionToken();
      onSessionExpiredListener?.();
    }
    throw parseApiError(payload, response.status);
  }

  return payload as T;
}

export { ApiClientError };
