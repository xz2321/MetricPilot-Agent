export const TOKEN_KEY = "metricpilot.auth_token";

export const AUTH_UNAUTHORIZED_EVENT = "metricpilot:unauthorized";

export interface JwtPayload {
  sub?: string;
  username?: string;
  role?: string;
  display_name?: string;
  iat?: number;
  exp?: number;
  jti?: string;
}

export function parseJwtPayload(token: string): JwtPayload | null {
  try {
    const parts = token.split(".");
    if (parts.length !== 3 || !parts[1]) return null;
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
    const binary = atob(padded);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const jsonText = new TextDecoder("utf-8").decode(bytes);
    const parsed = JSON.parse(jsonText) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as JwtPayload) : null;
  } catch {
    return null;
  }
}

export function getTokenRefreshDelayMs(
  token: string | null,
  nowMs = Date.now()
): number | null {
  if (!token) return null;
  const payload = parseJwtPayload(token);
  if (typeof payload?.exp !== "number" || !Number.isFinite(payload.exp)) {
    return null;
  }
  const expMs = payload.exp * 1000;
  if (expMs <= nowMs) return null;
  const remainingMs = expMs - nowMs;
  const totalTtlMs =
    typeof payload.iat === "number" &&
    Number.isFinite(payload.iat) &&
    payload.exp > payload.iat
      ? (payload.exp - payload.iat) * 1000
      : 7 * 24 * 3600 * 1000;
  const baseLeadMs = Math.min(
    24 * 3600 * 1000,
    Math.max(5 * 60 * 1000, Math.floor(totalTtlMs * 0.2))
  );
  const leadMs = Math.min(baseLeadMs, Math.floor(totalTtlMs * 0.5));
  if (remainingMs <= leadMs) return 0;
  return remainingMs - leadMs;
}

export function getAuthToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // ignore storage quota errors
  }
}

export function clearAuthToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore storage errors
  }
}

export function notifyUnauthorized(): void {
  clearAuthToken();
  window.dispatchEvent(new CustomEvent(AUTH_UNAUTHORIZED_EVENT));
}
