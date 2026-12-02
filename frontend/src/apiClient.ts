import { readError } from './payloadUtils';

export const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;
const AUTH_TOKEN_KEY = 'analytics-access-token';
const AUTH_USER_KEY = 'analytics-user-name';
const AUTH_BOOT_KEY = 'analytics-boot-id';

export class ApiError extends Error {
  readonly status: number;
  readonly isAuthError: boolean;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.isAuthError = status === 401;
  }
}

export function loadStoredToken(): string {
  // Prefer sessionStorage (tab-scoped); clear any legacy localStorage token.
  const legacy = localStorage.getItem(AUTH_TOKEN_KEY);
  if (legacy) {
    localStorage.removeItem(AUTH_TOKEN_KEY);
    if (!sessionStorage.getItem(AUTH_TOKEN_KEY)) {
      sessionStorage.setItem(AUTH_TOKEN_KEY, legacy);
    }
  }
  return sessionStorage.getItem(AUTH_TOKEN_KEY) || '';
}

export function loadStoredUserName(): string {
  return sessionStorage.getItem(AUTH_USER_KEY) || localStorage.getItem(AUTH_USER_KEY) || '';
}

export function loadStoredBootId(): string {
  return sessionStorage.getItem(AUTH_BOOT_KEY) || '';
}

export function saveStoredSession(token: string, userName?: string, bootId?: string): void {
  localStorage.removeItem(AUTH_TOKEN_KEY);
  sessionStorage.setItem(AUTH_TOKEN_KEY, token);
  if (userName !== undefined) {
    sessionStorage.setItem(AUTH_USER_KEY, userName);
    localStorage.removeItem(AUTH_USER_KEY);
  }
  if (bootId) {
    sessionStorage.setItem(AUTH_BOOT_KEY, bootId);
  }
}

export function clearStoredSession(): void {
  localStorage.removeItem(AUTH_TOKEN_KEY);
  localStorage.removeItem(AUTH_USER_KEY);
  sessionStorage.removeItem(AUTH_TOKEN_KEY);
  sessionStorage.removeItem(AUTH_USER_KEY);
  sessionStorage.removeItem(AUTH_BOOT_KEY);
}

export interface FetchJsonOptions {
  token?: string;
  timeoutMs?: number;
  signal?: AbortSignal;
  onUnauthorized?: () => void;
}

export async function fetchJsonWithTimeout(
  url: string,
  init: RequestInit = {},
  options: FetchJsonOptions = {},
): Promise<unknown> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(new Error('timeout')), timeoutMs);

  const onCallerAbort = () => controller.abort(options.signal?.reason);
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort(options.signal.reason);
    } else {
      options.signal.addEventListener('abort', onCallerAbort, { once: true });
    }
  }

  try {
    const response = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
        ...init.headers,
      },
    });
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) {
      options.onUnauthorized?.();
    }
    if (!response.ok) {
      throw new ApiError(readError(body, response.status), response.status);
    }
    return body;
  } catch (cause) {
    if (cause instanceof ApiError) throw cause;
    if (controller.signal.aborted) {
      if (options.signal?.aborted) {
        throw new Error('Request cancelled.');
      }
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s.`);
    }
    throw cause instanceof Error ? cause : new Error('Network request failed.');
  } finally {
    globalThis.clearTimeout(timer);
    options.signal?.removeEventListener('abort', onCallerAbort);
  }
}
