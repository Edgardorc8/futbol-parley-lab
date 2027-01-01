/* Almacenamiento del access token estrictamente en memoria JS (AGENTS.md §14).
 * Prohibido persistir access_token o refresh_token en localStorage / sessionStorage.
 */

interface MemoryTokenState {
  accessToken: string | null;
  expiresAt: number; // Unix timestamp en segundos
}

const state: MemoryTokenState = {
  accessToken: null,
  expiresAt: 0,
};

const PROACTIVE_REFRESH_MARGIN_SECONDS = 60;

export function getAccessToken(): string | null {
  return state.accessToken;
}

export function getExpiresAt(): number {
  return state.expiresAt;
}

export function setSessionToken(accessToken: string, expiresAt: number): void {
  state.accessToken = accessToken;
  state.expiresAt = expiresAt;
}

export function clearSessionToken(): void {
  state.accessToken = null;
  state.expiresAt = 0;
}

export function needsProactiveRefresh(nowSeconds = Math.floor(Date.now() / 1000)): boolean {
  if (!state.accessToken || state.expiresAt <= 0) {
    return false;
  }
  return state.expiresAt - nowSeconds < PROACTIVE_REFRESH_MARGIN_SECONDS;
}
