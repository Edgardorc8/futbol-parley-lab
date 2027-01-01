/* Parseo estricto del contrato de errores AGENTS.md §15 (sin any) */
import type { ApiErrorEnvelope } from "../types/api";

export class ApiClientError extends Error {
  readonly codigo: string;
  readonly mensaje: string;
  readonly accion: string | null;
  readonly detalles: Record<string, string> | null;
  readonly requestId: string | null;
  readonly status: number;

  constructor(params: {
    codigo: string;
    mensaje: string;
    status: number;
    accion?: string | null;
    detalles?: Record<string, string> | null;
    requestId?: string | null;
  }) {
    super(params.mensaje);
    this.name = "ApiClientError";
    this.codigo = params.codigo;
    this.mensaje = params.mensaje;
    this.status = params.status;
    this.accion = params.accion ?? null;
    this.detalles = params.detalles ?? null;
    this.requestId = params.requestId ?? null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isApiErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (!isRecord(value) || value.ok !== false || !isRecord(value.error)) {
    return false;
  }
  return typeof value.error.codigo === "string" && typeof value.error.mensaje === "string";
}

export function parseApiError(payload: unknown, status: number): ApiClientError {
  if (isApiErrorEnvelope(payload)) {
    return new ApiClientError({
      codigo: payload.error.codigo,
      mensaje: payload.error.mensaje,
      accion: payload.error.accion,
      detalles: payload.error.detalles,
      requestId: payload.request_id,
      status,
    });
  }

  if (isRecord(payload) && typeof payload.detail === "string") {
    return new ApiClientError({
      codigo: status >= 500 ? "ERR_SISTEMA_INTERNO" : "ERR_SOLICITUD",
      mensaje: payload.detail,
      accion: status >= 500 ? "Reintenta en unos segundos." : null,
      status,
    });
  }

  return new ApiClientError({
    codigo: status === 0 ? "ERR_RED_CONEXION" : "ERR_SISTEMA_INTERNO",
    mensaje:
      status === 0
        ? "No se pudo conectar con el servidor."
        : "No se pudo completar la operación.",
    accion: "Verifica tu conexión y reintenta.",
    status,
  });
}

export function toApiClientError(err: unknown): ApiClientError {
  if (err instanceof ApiClientError) {
    return err;
  }
  if (err instanceof Error) {
    return new ApiClientError({
      codigo: "ERR_RED_CONEXION",
      mensaje: err.message || "Error de conexión con el servidor.",
      accion: "Reintenta en unos segundos.",
      status: 0,
    });
  }
  return new ApiClientError({
    codigo: "ERR_SISTEMA_DESCONOCIDO",
    mensaje: "Error inesperado al procesar la solicitud.",
    accion: "Reintenta en unos segundos.",
    status: 0,
  });
}
