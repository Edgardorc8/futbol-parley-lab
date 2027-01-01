"""Controlador MVC /api/v1/auth/* inyectado con AuthApplicationService (§14)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import get_auth_service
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
from app.services.auth_service import AuthApplicationService, SessionBundle

router = APIRouter(prefix="/auth", tags=["auth"])


def _to_session_response(bundle: SessionBundle, response: Response) -> TokenSessionOut:
    set_refresh_cookie(response, bundle.refresh_token)
    return TokenSessionOut(
        access_token=bundle.access_token,
        token_type="bearer",
        expires_in=bundle.expires_in,
        expires_at=bundle.expires_at,
        user=bundle.user,
    )


@router.post("/register", response_model=RegisterOut, status_code=status.HTTP_201_CREATED)
def register_v1(
    payload: RegisterRequest,
    service: AuthApplicationService = Depends(get_auth_service),
) -> RegisterOut:
    """Registra un usuario nuevo en estado PENDING_APPROVAL."""
    user = service.register(
        email=payload.email,
        nombre=payload.nombre,
        password=payload.password,
        telefono=payload.telefono,
        plan_solicitado=payload.plan_solicitado,
        bankroll=payload.bankroll,
        referral_code=payload.referral_code,
    )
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
def login_v1(
    payload: LoginRequest,
    response: Response,
    service: AuthApplicationService = Depends(get_auth_service),
) -> TokenSessionOut:
    """Inicia sesión entregando access token en JSON y refresh token en cookie httpOnly."""
    bundle = service.login(email=payload.email, password=payload.password)
    return _to_session_response(bundle, response)


@router.post("/local_autologin", response_model=TokenSessionOut)
def local_autologin_v1(
    request: Request,
    response: Response,
    service: AuthApplicationService = Depends(get_auth_service),
) -> TokenSessionOut:
    """Auto-login local de administrador con triple candado (404 en VPS/proxy)."""
    import server as legacy_server

    if not legacy_server._es_local_autologin_permitido(request):
        raise AppError("ERR_RECURSO_NO_ENCONTRADO", "Recurso no encontrado.", status_code=404)
    bundle = service.local_autologin()
    return _to_session_response(bundle, response)


@router.post("/refresh", response_model=TokenSessionOut)
def refresh_v1(
    request: Request,
    response: Response,
    service: AuthApplicationService = Depends(get_auth_service),
) -> TokenSessionOut:
    """Rota el refresh token leído exclusivamente desde cookie httpOnly (§14)."""
    settings = get_settings()
    raw_ref = (request.cookies.get(settings.refresh_cookie_name) or "").strip()
    try:
        bundle = service.refresh_session(raw_ref)
    except AppError:
        clear_refresh_cookie(response, settings)
        raise
    return _to_session_response(bundle, response)


@router.post("/logout", response_model=LogoutOut)
def logout_v1(
    request: Request,
    response: Response,
    service: AuthApplicationService = Depends(get_auth_service),
) -> LogoutOut:
    """Revoca sesiones en BD y borra la cookie httpOnly de refresh (§14)."""
    settings = get_settings()
    cookie_ref = (request.cookies.get(settings.refresh_cookie_name) or "").strip()
    service.logout(cookie_refresh_token=cookie_ref, user_id=get_optional_user_id(request))
    clear_refresh_cookie(response, settings)
    return LogoutOut(revoked=True)


@router.get("/me")
def me_v1(user: dict[str, Any] = Depends(get_current_user_v1)) -> dict[str, Any]:
    """Retorna el perfil autenticado directamente (§15)."""
    return user
