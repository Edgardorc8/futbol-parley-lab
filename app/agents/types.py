"""Tipos estrictos y mapeos 1:1 por tipo de apuesta para la arquitectura Multi-Agente V4."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, Protocol, TypedDict

SpecialistDomain = Literal[
    "1x2",
    "doble_oportunidad",
    "handicap",
    "goles_totales",
    "btts",
    "corners",
    "tarjetas",
]

DOMINIOS_ESPECIALISTAS: tuple[SpecialistDomain, ...] = (
    "1x2",
    "doble_oportunidad",
    "handicap",
    "goles_totales",
    "btts",
    "corners",
    "tarjetas",
)

FAMILY_TO_DOMAIN: dict[str, SpecialistDomain] = {
    "1X2": "1x2",
    "DO_SE": "doble_oportunidad",
    "HANDICAP": "handicap",
    "OU25": "goles_totales",
    "GOLES_OTROS": "goles_totales",
    "GOLES": "goles_totales",
    "BTTS": "btts",
    "CORNERS": "corners",
    "TARJETAS": "tarjetas",
}

DOMAIN_TO_FAMILIES: dict[SpecialistDomain, tuple[str, ...]] = {
    "1x2": ("1X2",),
    "doble_oportunidad": ("DO_SE",),
    "handicap": ("HANDICAP",),
    "goles_totales": ("OU25", "GOLES_OTROS", "GOLES"),
    "btts": ("BTTS",),
    "corners": ("CORNERS",),
    "tarjetas": ("TARJETAS",),
}

PROFILE_TO_DOMAINS: dict[str, tuple[SpecialistDomain, ...]] = {
    "1x2": ("1x2", "doble_oportunidad"),
    "goles": ("goles_totales", "btts"),
    "corners": ("corners",),
    "tarjetas": ("tarjetas",),
    "seguro": DOMINIOS_ESPECIALISTAS,
    "equilibrado": DOMINIOS_ESPECIALISTAS,
    "valor": DOMINIOS_ESPECIALISTAS,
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
