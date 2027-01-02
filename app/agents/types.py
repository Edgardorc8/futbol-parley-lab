"""Tipos estrictos y mapeos de dominio para la arquitectura Multi-Agente."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, Protocol, TypedDict

SpecialistDomain = Literal["resultado", "goles", "corners", "tarjetas"]

DOMINIOS_ESPECIALISTAS: tuple[SpecialistDomain, ...] = (
    "resultado",
    "goles",
    "corners",
    "tarjetas",
)

FAMILY_TO_DOMAIN: dict[str, SpecialistDomain] = {
    "1X2": "resultado",
    "DO_SE": "resultado",
    "HANDICAP": "resultado",
    "OU25": "goles",
    "GOLES_OTROS": "goles",
    "GOLES": "goles",
    "BTTS": "goles",
    "CORNERS": "corners",
    "TARJETAS": "tarjetas",
}

DOMAIN_TO_FAMILIES: dict[SpecialistDomain, tuple[str, ...]] = {
    "resultado": ("1X2", "DO_SE", "HANDICAP"),
    "goles": ("OU25", "GOLES_OTROS", "GOLES", "BTTS"),
    "corners": ("CORNERS",),
    "tarjetas": ("TARJETAS",),
}

PROFILE_TO_DOMAINS: dict[str, tuple[SpecialistDomain, ...]] = {
    "1x2": ("resultado",),
    "goles": ("goles",),
    "corners": ("corners",),
    "tarjetas": ("tarjetas",),
    "seguro": ("resultado", "goles", "corners", "tarjetas"),
    "equilibrado": ("resultado", "goles", "corners", "tarjetas"),
    "valor": ("resultado", "goles", "corners", "tarjetas"),
}


class JudgeVerdict(TypedDict, total=False):
    veredicto: str
    nota: str
    id_alternativo: str


class SpecialistResult(TypedDict):
    dominio: SpecialistDomain
    raw: dict[str, Any]
    modelo: str
    proveedor: str


class LLMRouterCallable(Protocol):
    def __call__(
        self,
        prompt: str,
        *,
        cadena: list[str],
        rol: str = "analista",
        temperatura: float = 0.22,
        gemini_modelos: tuple[str, ...] | None = None,
        on_progress: Callable[..., Any] | None = None,
    ) -> tuple[dict[str, Any], str, str]: ...
