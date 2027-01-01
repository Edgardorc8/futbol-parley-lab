"""Núcleo transversal de configuración, seguridad, errores, middleware y paginación."""
from app.core.config import AppSettings, get_settings
from app.core.errors import AppError, build_error_envelope, register_exception_handlers
from app.core.middleware import RequestContextMiddleware
from app.core.pagination import CursorToken, decode_cursor, encode_cursor, validate_limit

__all__ = [
    "AppError",
    "AppSettings",
    "CursorToken",
    "RequestContextMiddleware",
    "build_error_envelope",
    "decode_cursor",
    "encode_cursor",
    "get_settings",
    "register_exception_handlers",
    "validate_limit",
]
