"""Contrato unificado de errores HTTP y trazabilidad por request_id (AGENTS.md §15)."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import error_telemetry as ERR

_LEGACY_CODE_MAP: dict[str, tuple[str, str | None]] = {
    "AUTH_REQUIRED": ("ERR_AUTH_REQUIRED", "Inicia sesión para continuar."),
    "TOKEN_INVALID": ("ERR_AUTH_TOKEN_EXPIRED", "Inicia sesión nuevamente."),
    "USER_NOT_FOUND": ("ERR_AUTH_USER_NOT_FOUND", "Verifica tu cuenta o inicia sesión de nuevo."),
    "ACCOUNT_SUSPENDED": ("ERR_AUTH_ACCOUNT_SUSPENDED", "Contacta al administrador."),
    "ACCOUNT_PENDING_APPROVAL": (
        "ERR_AUTH_PENDING_APPROVAL",
        "Reporta tu pago o espera la aprobación administrativa.",
    ),
    "SUBSCRIPTION_EXPIRED": (
        "ERR_AUTH_SUBSCRIPTION_EXPIRED",
        "Renueva tu plan para recuperar el acceso.",
    ),
    "ADMIN_REQUIRED": ("ERR_AUTH_FORBIDDEN", "Vuelve al panel principal."),
    "INVALID_CREDENTIALS": (
        "ERR_AUTH_INVALID_CREDENTIALS",
        "Revisa tu correo y contraseña e intenta de nuevo.",
    ),
    "REFRESH_INVALID": ("ERR_AUTH_REFRESH_INVALID", "Inicia sesión nuevamente."),
}

_STATUS_DEFAULT_CODE: dict[int, tuple[str, str]] = {
    400: ("ERR_VALIDACION_SOLICITUD", "La solicitud contiene datos inválidos."),
    401: ("ERR_AUTH_REQUIRED", "Debes iniciar sesión para continuar."),
    403: ("ERR_AUTH_FORBIDDEN", "No tienes permiso para realizar esta acción."),
    404: ("ERR_RECURSO_NO_ENCONTRADO", "El recurso solicitado no existe."),
    409: ("ERR_CONFLICTO_RECURSO", "La operación entra en conflicto con el estado actual."),
    422: ("ERR_VALIDACION_PAYLOAD", "Revisa los campos enviados."),
    429: ("ERR_LIMITE_SOLICITUDES", "Se superó el límite temporal de solicitudes."),
}


class AppError(Exception):
    """Excepción de dominio/aplicación serializable al envelope estándar AGENTS.md §15."""

    def __init__(
        self,
        codigo: str,
        mensaje: str,
        *,
        status_code: int = 400,
        accion: str | None = None,
        detalles: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.status_code = int(status_code)
        self.accion = accion
        self.detalles = detalles


def generate_request_id() -> str:
    """Genera un identificador único trazable con prefijo req_."""
    return f"req_{uuid.uuid4().hex[:16]}"


def get_request_id(request: Request) -> str:
    """Obtiene el request_id asociado al request actual o crea uno si falta."""
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    req_id = generate_request_id()
    request.state.request_id = req_id
    return req_id


def is_v1_path(path: str) -> bool:
    """Indica si la ruta corresponde al contrato versionado /api/v1/."""
    return path == "/api/v1" or path.startswith("/api/v1/")


def build_error_envelope(
    codigo: str,
    mensaje: str,
    request_id: str,
    *,
    accion: str | None = None,
    detalles: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construye el payload estándar de error (AGENTS.md §15)."""
    return {
        "ok": False,
        "error": {
            "codigo": codigo,
            "mensaje": mensaje,
            "accion": accion,
            "detalles": detalles,
        },
        "request_id": request_id,
    }


def _map_http_exception(exc: StarletteHTTPException) -> tuple[str, str, str | None, dict[str, Any] | None]:
    detail = exc.detail
    if isinstance(detail, dict):
        raw_code = str(detail.get("codigo") or detail.get("code") or "").strip().upper()
        mapped = _LEGACY_CODE_MAP.get(raw_code)
        if mapped:
            codigo, accion_def = mapped
        elif raw_code.startswith("ERR_"):
            codigo, accion_def = raw_code, None
        else:
            codigo, _ = _STATUS_DEFAULT_CODE.get(
                exc.status_code,
                ("ERR_SISTEMA_ERROR", "No se pudo completar la solicitud."),
            )
            accion_def = None
        mensaje = str(
            detail.get("mensaje")
            or detail.get("message")
            or _STATUS_DEFAULT_CODE.get(exc.status_code, ("", "No se pudo completar la solicitud."))[1]
        )
        accion = detail.get("accion") if "accion" in detail else accion_def
        detalles = detail.get("detalles") if isinstance(detail.get("detalles"), dict) else None
        return codigo, mensaje, (str(accion) if accion is not None else None), detalles

    codigo, default_msg = _STATUS_DEFAULT_CODE.get(
        exc.status_code,
        ("ERR_SISTEMA_ERROR", "No se pudo completar la solicitud."),
    )
    mensaje = str(detail).strip() if detail else default_msg
    return codigo, mensaje, None, None


def _extract_optional_uid(request: Request) -> int | None:
    try:
        import auth_service as AUTH

        auth_hdr = (request.headers.get("authorization") or "").strip()
        if not auth_hdr.lower().startswith("bearer "):
            return None
        tok = auth_hdr[7:].strip()
        if not tok:
            return None
        payload = AUTH.decodificar_access_token(tok)
        if payload and payload.get("uid"):
            return int(payload["uid"])
    except Exception:
        return None
    return None


def register_exception_handlers(app: FastAPI) -> None:
    """Registra los handlers globales de error preservando compatibilidad legacy en /api/*."""

    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        req_id = get_request_id(request)
        body = build_error_envelope(
            exc.codigo,
            exc.mensaje,
            req_id,
            accion=exc.accion,
            detalles=exc.detalles,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            headers={"X-Request-Id": req_id},
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        req_id = get_request_id(request)
        if not is_v1_path(request.url.path):
            return JSONResponse(
                status_code=422,
                content={"detail": exc.errors()},
                headers={"X-Request-Id": req_id},
            )
        detalles: dict[str, Any] = {}
        for err in exc.errors():
            loc_parts = [str(p) for p in err.get("loc", ()) if str(p) not in ("body", "query", "path")]
            field = ".".join(loc_parts) or "payload"
            detalles[field] = str(err.get("msg") or "Valor inválido.")
        body = build_error_envelope(
            "ERR_VALIDACION_PAYLOAD",
            "Algunos campos enviados no son válidos.",
            req_id,
            accion="Corrige los campos señalados e intenta de nuevo.",
            detalles=detalles or None,
        )
        return JSONResponse(
            status_code=422,
            content=body,
            headers={"X-Request-Id": req_id},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        req_id = get_request_id(request)
        extra_headers = dict(exc.headers or {})
        extra_headers["X-Request-Id"] = req_id
        if not is_v1_path(request.url.path):
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=extra_headers,
            )
        codigo, mensaje, accion, detalles = _map_http_exception(exc)
        body = build_error_envelope(
            codigo,
            mensaje,
            req_id,
            accion=accion,
            detalles=detalles,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body,
            headers=extra_headers,
        )

    @app.exception_handler(Exception)
    async def _handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        req_id = get_request_id(request)
        uid = _extract_optional_uid(request)
        ERR.registrar_error(
            "backend",
            "ERR_SISTEMA_INTERNO",
            f"{type(exc).__name__}: {exc}",
            endpoint_o_vista=f"{request.method} {request.url.path}",
            severidad="CRITICAL",
            user_id=uid,
            contexto={"query": str(request.url.query)[:200], "request_id": req_id},
            exc=exc,
        )
        if not is_v1_path(request.url.path):
            return JSONResponse(
                status_code=500,
                content={"detail": "Ocurrió un inconveniente temporal. Intenta de nuevo en unos segundos."},
                headers={"X-Request-Id": req_id},
            )
        body = build_error_envelope(
            "ERR_SISTEMA_INTERNO",
            "No se pudo completar la operación por un error interno.",
            req_id,
            accion="Reintenta en unos segundos.",
        )
        return JSONResponse(
            status_code=500,
            content=body,
            headers={"X-Request-Id": req_id},
        )
