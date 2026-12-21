const TOKEN_KEY = "metricpilot.auth_token";

export const AUTH_UNAUTHORIZED_EVENT = "metricpilot:unauthorized";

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
