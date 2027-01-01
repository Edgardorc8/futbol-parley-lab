"""Seguridad, cookies httpOnly de refresh y dependencias de autorización V1 (AGENTS.md §14)."""
from __future__ import annotations

from typing import Any

from fastapi import Depends, Request, Response

import auth_service as AUTH
from app.core.config import AppSettings, get_settings
from app.core.errors import AppError


def set_refresh_cookie(
    response: Response,
    refresh_token: str,
    settings: AppSettings | None = None,
) -> None:
    """Establece el refresh token en cookie httpOnly, Secure, SameSite=Strict (§14)."""
    cfg = settings or get_settings()
    response.set_cookie(
        key=cfg.refresh_cookie_name,
        value=refresh_token,
        max_age=cfg.refresh_cookie_max_age,
        path=cfg.refresh_cookie_path,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.refresh_cookie_samesite,
    )


def clear_refresh_cookie(
    response: Response,
    settings: AppSettings | None = None,
) -> None:
    """Elimina la cookie httpOnly de refresh token en logout o revocación."""
    cfg = settings or get_settings()
    response.delete_cookie(
        key=cfg.refresh_cookie_name,
        path=cfg.refresh_cookie_path,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.refresh_cookie_samesite,
    )


def extract_bearer_token(request: Request) -> str | None:
    """Extrae el access token JWT del encabezado Authorization: Bearer."""
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok
    return None


def get_optional_user_id(request: Request) -> int | None:
    """Retorna el user_id del Bearer token si es válido, o None sin fallar."""
    tok = extract_bearer_token(request)
    if not tok:
        return None
    payload = AUTH.decodificar_access_token(tok)
    if not payload or not payload.get("uid"):
        return None
    try:
        return int(payload["uid"])
    except (TypeError, ValueError):
        return None


def get_current_user_v1(request: Request) -> dict[str, Any]:
    """Valida el access token Bearer en /api/v1/* y retorna el usuario completo."""
    tok = extract_bearer_token(request)
    if not tok:
        raise AppError(
            "ERR_AUTH_REQUIRED",
            "Debes iniciar sesión para continuar.",
            status_code=401,
            accion="Inicia sesión nuevamente.",
        )
    payload = AUTH.decodificar_access_token(tok)
    if not payload or not payload.get("uid"):
        raise AppError(
            "ERR_AUTH_TOKEN_EXPIRED",
            "La sesión expiró o el token no es válido.",
            status_code=401,
            accion="Inicia sesión nuevamente.",
        )
    usr = AUTH.obtener_usuario_completo(int(payload["uid"]))
    if not usr:
        raise AppError(
            "ERR_AUTH_USER_NOT_FOUND",
            "Usuario no encontrado.",
            status_code=401,
            accion="Inicia sesión con una cuenta válida.",
        )
    if usr.get("status") == "SUSPENDED":
        raise AppError(
            "ERR_AUTH_ACCOUNT_SUSPENDED",
            "Tu cuenta está suspendida.",
            status_code=403,
            accion="Contacta al administrador.",
        )
    return usr


def require_active_subscription_v1(
    user: dict[str, Any] = Depends(get_current_user_v1),
) -> dict[str, Any]:
    """Exige rol admin o suscripción activa vigente."""
    if user.get("role") == "admin":
        return user
    sub = user.get("subscription") or {}
    if user.get("status") == "PENDING_APPROVAL" or sub.get("status") == "PENDING":
        raise AppError(
            "ERR_AUTH_PENDING_APPROVAL",
            "Tu cuenta espera aprobación administrativa.",
            status_code=403,
            accion="Reporta tu pago para activar el acceso.",
        )
    if not user.get("acceso_activo"):
        raise AppError(
            "ERR_AUTH_SUBSCRIPTION_EXPIRED",
            "Tu suscripción venció o no está activa.",
            status_code=403,
            accion="Renueva tu plan para recuperar el acceso.",
        )
    return user


def require_admin_v1(
    user: dict[str, Any] = Depends(get_current_user_v1),
) -> dict[str, Any]:
    """Exige rol estricto admin (AGENTS.md §14)."""
    if user.get("role") != "admin":
        raise AppError(
            "ERR_AUTH_FORBIDDEN",
            "Acceso restringido a administradores.",
            status_code=403,
            accion="Vuelve al panel principal.",
        )
    return user
