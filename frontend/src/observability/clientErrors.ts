/* Observabilidad frontend -> POST /api/v1/errors/client (AGENTS.md §19) */
import { getAccessToken } from "../auth/tokenStore";

const EXTENSION_RE = /(?:chrome|moz|safari|safari-web|edge|ms-browser)-extension:\/\//i;
let installed = false;

function isExtensionNoise(msg: string, stack: string, source: string): boolean {
  return EXTENSION_RE.test(msg) || EXTENSION_RE.test(stack) || EXTENSION_RE.test(source);
}

export function reportClientError(params: {
  codigo: string;
  mensaje: string;
  stack?: string;
  endpointOVista?: string;
  severidad?: "ERROR" | "WARN" | "CRITICAL";
}): void {
  const stack = params.stack ?? "";
  if (isExtensionNoise(params.mensaje, stack, params.endpointOVista ?? "")) {
    return;
  }

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  const token = getAccessToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const ruta = typeof window !== "undefined" ? window.location.pathname : "";
  const buildHash = typeof __APP_BUILD_HASH__ === "string" ? __APP_BUILD_HASH__ : "v4-dev";

  void fetch("/api/v1/errors/client", {
    method: "POST",
    credentials: "include",
    headers,
    keepalive: true,
    body: JSON.stringify({
      codigo: params.codigo,
      mensaje: params.mensaje.slice(0, 1000),
      stack: stack.slice(0, 3500),
      endpoint_o_vista: params.endpointOVista || ruta,
      severidad: params.severidad ?? "ERROR",
      ruta,
      build_hash: buildHash,
    }),
  }).catch(() => {
    // Nunca fallar por telemetría
  });
}

export function installGlobalErrorHandlers(): void {
  if (installed || typeof window === "undefined") {
    return;
  }
  installed = true;

  window.addEventListener("error", (event: ErrorEvent) => {
    const stack = event.error instanceof Error ? event.error.stack ?? "" : "";
    if (isExtensionNoise(event.message || "", stack, event.filename || "")) {
      return;
    }
    reportClientError({
      codigo: "ERR_FRONTEND_WINDOW_ERROR",
      mensaje: event.message || "Error de ejecución en cliente.",
      stack,
      endpointOVista: window.location.pathname,
    });
  });

  window.addEventListener("unhandledrejection", (event: PromiseRejectionEvent) => {
    const reason = event.reason;
    const mensaje =
      reason instanceof Error ? reason.message : String(reason ?? "Promesa rechazada sin manejar");
    const stack = reason instanceof Error ? reason.stack ?? "" : "";
    if (isExtensionNoise(mensaje, stack, "")) {
      return;
    }
    reportClientError({
      codigo: "ERR_FRONTEND_UNHANDLED_REJECTION",
      mensaje,
      stack,
      endpointOVista: window.location.pathname,
    });
  });
}
