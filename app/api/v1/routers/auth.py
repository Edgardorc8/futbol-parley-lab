"""Router de autenticación /api/v1/auth/* con cookie httpOnly (AGENTS.md §14)."""
from __future__ import annotations

import datetime as dt
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status

import auth_service as AUTH
import historial as H
from app.api.v1.schemas.auth import (
    LoginRequest,
    LogoutOut,
    RegisterOut,
    RegisterRequest,
    TokenSessionOut,
)
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import (
    clear_refresh_cookie,
    get_current_user_v1,
    get_optional_user_id,
    set_refresh_cookie,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _build_token_session(user: dict[str, Any], access_token: str) -> TokenSessionOut:
    settings = get_settings()
    now_ts = int(dt.datetime.now(dt.UTC).timestamp())
    payload = AUTH.decodificar_access_token(access_token) or {}
    exp_ts = int(payload.get("exp") or (now_ts + settings.access_token_ttl_seconds))
    ttl = max(0, exp_ts - now_ts)
    return TokenSessionOut(
        access_token=access_token,
        token_type="bearer",
        expires_in=ttl,
        expires_at=exp_ts,
        user=user,
    )


@router.post("/register", response_model=RegisterOut, status_code=status.HTTP_201_CREATED)
def register_v1(payload: RegisterRequest) -> RegisterOut:
    """Registra un usuario nuevo en estado PENDING_APPROVAL."""
    try:
        user = AUTH.registrar_usuario(
            email=payload.email,
            nombre=payload.nombre,
            password=payload.password,
            telefono=payload.telefono,
            plan_solicitado=payload.plan_solicitado.strip().lower(),
            bankroll_inicial=float(payload.bankroll),
            referral_code=payload.referral_code.strip(),
        )
    except ValueError as exc:
        raise AppError(
            "ERR_AUTH_REGISTER_INVALID",
            str(exc),
            status_code=400,
            accion="Revisa los datos ingresados e intenta de nuevo.",
        ) from exc

    try:
        import server as legacy_server

        legacy_server._publicar_evento_sse("admin_update", {"tipo": "register", "user_id": user.get("id")})
    except Exception:
        pass

    return RegisterOut(
        user=user,
        mensaje="Cuenta registrada. Quedó en espera de aprobación administrativa.",
    )


@router.post("/login", response_model=TokenSessionOut)
def login_v1(payload: LoginRequest, response: Response) -> TokenSessionOut:
    """Inicia sesión: entrega access token en JSON y refresh token solo en cookie httpOnly."""
    try:
        res = AUTH.autenticar_usuario(payload.email, payload.password)
    except ValueError as exc:
        raise AppError(
            "ERR_AUTH_INVALID_CREDENTIALS",
            "Correo o contraseña incorrectos.",
            status_code=401,
            accion="Verifica tus credenciales e intenta nuevamente.",
        ) from exc
    except PermissionError as exc:
        raise AppError(
            "ERR_AUTH_ACCOUNT_SUSPENDED",
            "Tu cuenta está suspendida.",
            status_code=403,
            accion="Contacta al administrador.",
        ) from exc

    set_refresh_cookie(response, str(res["refresh_token"]))
    return _build_token_session(res["user"], str(res["access_token"]))


@router.post("/local_autologin", response_model=TokenSessionOut)
def local_autologin_v1(request: Request, response: Response) -> TokenSessionOut:
    """Auto-login local de administrador con triple candado (desactivado en VPS/proxy)."""
    import server as legacy_server

    if not legacy_server._es_local_autologin_permitido(request):
        raise AppError(
            "ERR_RECURSO_NO_ENCONTRADO",
            "Recurso no encontrado.",
            status_code=404,
        )
    H.migrar_esquema(H.DB)
    admin_user: dict[str, Any] | None = None
    with H._conn() as c:
        row = c.execute(
            "SELECT id FROM users WHERE role='admin' AND status='ACTIVE' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row:
            admin_user = AUTH.obtener_usuario_completo(int(row["id"]))
    if admin_user is None:
        try:
            admin_user = AUTH.asegurar_admin_env()
        except Exception:
            admin_user = None
    if admin_user is None:
        admin_user = AUTH.registrar_usuario(
            email="admin@local.parley",
            nombre="Admin Local",
            password=secrets.token_urlsafe(24),
            role="admin",
            status="ACTIVE",
            plan_solicitado="vip",
        )
    access_token = AUTH.crear_access_token(admin_user)
    refresh_token = AUTH.crear_refresh_token(int(admin_user["id"]))
    set_refresh_cookie(response, refresh_token)
    return _build_token_session(admin_user, access_token)


@router.post("/refresh", response_model=TokenSessionOut)
def refresh_v1(request: Request, response: Response) -> TokenSessionOut:
    """Rota el refresh token leído exclusivamente desde cookie httpOnly (§14)."""
    settings = get_settings()
    raw_ref = (request.cookies.get(settings.refresh_cookie_name) or "").strip()
    if not raw_ref:
        clear_refresh_cookie(response, settings)
        raise AppError(
            "ERR_AUTH_REFRESH_INVALID",
            "La sesión expiró.",
            status_code=401,
            accion="Inicia sesión nuevamente.",
        )
    rotated = AUTH.rotar_refresh_token(raw_ref)
    if not rotated:
        clear_refresh_cookie(response, settings)
        raise AppError(
            "ERR_AUTH_REFRESH_INVALID",
            "La sesión expiró o fue revocada.",
            status_code=401,
            accion="Inicia sesión nuevamente.",
        )
    user, new_refresh = rotated
    access_token = AUTH.crear_access_token(user)
    set_refresh_cookie(response, new_refresh, settings)
    return _build_token_session(user, access_token)


@router.post("/logout", response_model=LogoutOut)
def logout_v1(request: Request, response: Response) -> LogoutOut:
    """Revoca sesiones activas en BD y limpia la cookie httpOnly de refresh (§14)."""
    settings = get_settings()
    cookie_ref = (request.cookies.get(settings.refresh_cookie_name) or "").strip()
    if cookie_ref:
        AUTH.revocar_refresh_token(cookie_ref)
    uid = get_optional_user_id(request)
    if uid is not None:
        AUTH.revocar_todas_sesiones_usuario(uid)
    clear_refresh_cookie(response, settings)
    return LogoutOut(revoked=True)


@router.get("/me")
def me_v1(user: dict[str, Any] = Depends(get_current_user_v1)) -> dict[str, Any]:
    """Retorna el perfil autenticado directamente (§15)."""
    return user
