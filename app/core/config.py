"""Configuración centralizada y tipada de la aplicación (AGENTS.md §14, §16, §19, §20)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

SameSiteMode = Literal["strict", "lax", "none"]


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _parse_samesite_env(name: str, default: SameSiteMode = "strict") -> SameSiteMode:
    raw = (os.environ.get(name) or default).strip().lower()
    if raw == "lax":
        return "lax"
    if raw == "none":
        return "none"
    return "strict"


@dataclass(frozen=True)
class AppSettings:
    """Parámetros normativos del backend V4."""

    refresh_cookie_name: str = "fpl_refresh_token"
    refresh_cookie_path: str = "/api/v1/auth/refresh"
    refresh_cookie_max_age: int = 30 * 24 * 3600
    refresh_cookie_samesite: SameSiteMode = "strict"
    cookie_secure: bool = True
    access_token_ttl_seconds: int = 12 * 3600
    default_page_limit: int = 50
    max_page_limit: int = 200
    legacy_sunset_http_date: str = "Wed, 30 Jun 2027 00:00:00 GMT"
    build_hash: str = "v4-dev"


def get_settings() -> AppSettings:
    """Construye la configuración leyendo variables de entorno con valores seguros por defecto."""
    return AppSettings(
        cookie_secure=_parse_bool_env("FPL_COOKIE_SECURE", True),
        refresh_cookie_samesite=_parse_samesite_env("FPL_COOKIE_SAMESITE", "strict"),
        build_hash=(os.environ.get("FPL_BUILD_HASH") or "v4-dev").strip()[:48],
    )
