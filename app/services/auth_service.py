"""Servicio de aplicación OOP para autenticación, sesiones y cookies httpOnly (§14)."""
from __future__ import annotations

import datetime as dt
import secrets
from dataclasses import dataclass
from typing import Any

import auth_service as AUTH
import historial as H
from app.core.config import AppSettings, get_settings
from app.core.errors import AppError
from app.domain.ports.repositories import UserRepositoryPort


@dataclass(frozen=True)
class SessionBundle:
    """Resultado de sesión emitida (access token para JSON, refresh token para cookie httpOnly)."""

    access_token: str
    refresh_token: str
    expires_in: int
    expires_at: int
    user: dict[str, Any]


class AuthApplicationService:
    """Orquesta registro, login, rotación de refresh tokens y cierre de sesión."""

    def __init__(
        self,
        user_repo: UserRepositoryPort,
        settings: AppSettings | None = None,
    ) -> None:
        self._user_repo = user_repo
        self._settings = settings or get_settings()

    def _build_bundle(
        self,
        user: dict[str, Any],
        access_token: str,
        refresh_token: str,
    ) -> SessionBundle:
        now_ts = int(dt.datetime.now(dt.UTC).timestamp())
        payload = AUTH.decodificar_access_token(access_token) or {}
        exp_ts = int(payload.get("exp") or (now_ts + self._settings.access_token_ttl_seconds))
        return SessionBundle(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=max(0, exp_ts - now_ts),
            expires_at=exp_ts,
            user=user,
        )

    def register(
        self,
        *,
        email: str,
        nombre: str,
        password: str,
        telefono: str = "",
        plan_solicitado: str = "basico",
        bankroll: float = 100.0,
        referral_code: str = "",
    ) -> dict[str, Any]:
        """Registra una cuenta nueva en estado PENDING_APPROVAL."""
        try:
            return AUTH.registrar_usuario(
                email=email,
                nombre=nombre,
                password=password,
                telefono=telefono,
                plan_solicitado=plan_solicitado.strip().lower(),
                bankroll_inicial=float(bankroll),
                referral_code=referral_code.strip(),
            )
        except ValueError as exc:
            raise AppError(
                "ERR_AUTH_REGISTER_INVALID",
                str(exc),
                status_code=400,
                accion="Revisa los datos ingresados e intenta de nuevo.",
            ) from exc

    def login(self, *, email: str, password: str) -> SessionBundle:
        """Autentica credenciales y emite access token + refresh token."""
        try:
            res = AUTH.autenticar_usuario(email, password)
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
        return self._build_bundle(
            res["user"],
            str(res["access_token"]),
            str(res["refresh_token"]),
        )

    def local_autologin(self) -> SessionBundle:
        """Resuelve o crea el admin local activo y emite sesión."""
        H.migrar_esquema(H.DB)
        admin_user: dict[str, Any] | None = None
        admin_id = self._user_repo.find_first_active_admin_id()
        if admin_id is not None:
            admin_user = AUTH.obtener_usuario_completo(admin_id)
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
        return self._build_bundle(admin_user, access_token, refresh_token)

    def refresh_session(self, raw_refresh_token: str) -> SessionBundle:
        """Rota atómicamente un refresh token válido; falla con ERR_AUTH_REFRESH_INVALID."""
        cleaned = raw_refresh_token.strip()
        if not cleaned:
            raise AppError(
                "ERR_AUTH_REFRESH_INVALID",
                "La sesión expiró.",
                status_code=401,
                accion="Inicia sesión nuevamente.",
            )
        rotated = AUTH.rotar_refresh_token(cleaned)
        if not rotated:
            raise AppError(
                "ERR_AUTH_REFRESH_INVALID",
                "La sesión expiró o fue revocada.",
                status_code=401,
                accion="Inicia sesión nuevamente.",
            )
        user, new_refresh = rotated
        access_token = AUTH.crear_access_token(user)
        return self._build_bundle(user, access_token, new_refresh)

    def logout(self, *, cookie_refresh_token: str, user_id: int | None) -> None:
        """Revoca en BD tanto la cookie recibida como las sesiones activas del usuario."""
        cleaned = cookie_refresh_token.strip()
        if cleaned:
            AUTH.revocar_refresh_token(cleaned)
        if user_id is not None:
            AUTH.revocar_todas_sesiones_usuario(int(user_id))
