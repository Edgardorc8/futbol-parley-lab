import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearSessionToken,
  getAccessToken,
  needsProactiveRefresh,
  setSessionToken,
} from "../auth/tokenStore";
import {
  ApiClientError,
  apiRequest,
  registerSessionExpiredHandler,
} from "./httpClient";

describe("httpClient y tokenStore en memoria (§14 y §15)", () => {
  beforeEach(() => {
    clearSessionToken();
    registerSessionExpiredHandler(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearSessionToken();
  });

  it("detecta refresh proactivo cuando faltan menos de 60 segundos para expirar", () => {
    const now = Math.floor(Date.now() / 1000);
    setSessionToken("tok_expiring", now + 30);
    expect(needsProactiveRefresh(now)).toBe(true);

    setSessionToken("tok_fresh", now + 600);
    expect(needsProactiveRefresh(now)).toBe(false);
  });

  it("ejecuta un único refresh reactivo ante 401 y reintenta la petición original", async () => {
    const now = Math.floor(Date.now() / 1000);
    setSessionToken("tok_old", now + 600);

    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ok: false,
            error: {
              codigo: "ERR_AUTH_TOKEN_EXPIRED",
              mensaje: "La sesión expiró.",
              accion: "Inicia sesión nuevamente.",
              detalles: null,
            },
            request_id: "req_111",
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            access_token: "tok_rotated",
            token_type: "bearer",
            expires_in: 3600,
            expires_at: now + 3600,
            user: { id: 1, email: "a@b.com" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], has_more: false, limit: 50 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const data = await apiRequest<{ items: unknown[] }>("/api/v1/picks");
    expect(data.items).toEqual([]);
    expect(getAccessToken()).toBe("tok_rotated");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("limpia sesión y dispara redirect cuando falla el refresh tras 401", async () => {
    const now = Math.floor(Date.now() / 1000);
    setSessionToken("tok_old", now + 600);
    const onExpired = vi.fn();
    registerSessionExpiredHandler(onExpired);

    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ok: false,
            error: {
              codigo: "ERR_AUTH_TOKEN_EXPIRED",
              mensaje: "La sesión expiró.",
              accion: "Inicia sesión nuevamente.",
              detalles: null,
            },
            request_id: "req_222",
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(new Response(null, { status: 401 }));

    await expect(apiRequest("/api/v1/picks")).rejects.toBeInstanceOf(ApiClientError);
    expect(getAccessToken()).toBeNull();
    expect(onExpired).toHaveBeenCalledTimes(1);
  });
});
