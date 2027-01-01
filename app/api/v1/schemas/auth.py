"""Esquemas Pydantic v2 para autenticación y sesión /api/v1/auth/* (AGENTS.md §14)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    """Credenciales de inicio de sesión."""

    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    """Solicitud de registro de nueva cuenta."""

    email: str = Field(min_length=3, max_length=160)
    nombre: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8, max_length=256)
    telefono: str = Field(default="", max_length=40)
    plan_solicitado: str = Field(default="basico", max_length=32)
    bankroll: float = Field(default=100.0, ge=1.0, le=1_000_000.0)
    referral_code: str = Field(default="", max_length=40)


class TokenSessionOut(BaseModel):
    """Respuesta de sesión activa.

    El refresh token viaja únicamente en cookie httpOnly y jamás se expone en el cuerpo JSON.
    """

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    expires_at: int
    user: dict[str, Any]


class RegisterOut(BaseModel):
    """Respuesta de cuenta creada en espera de aprobación."""

    user: dict[str, Any]
    mensaje: str


class LogoutOut(BaseModel):
    """Confirmación de cierre de sesión."""

    revoked: bool = True
