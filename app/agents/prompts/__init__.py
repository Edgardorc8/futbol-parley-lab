"""Prompt Registry versionado de especialistas por tipo de apuesta y Juez Escéptico."""
from __future__ import annotations

from typing import Any

from app.agents.prompts.auditor_juez import construir_prompt_juez
from app.agents.prompts.corners import construir_prompt_corners
from app.agents.prompts.goles import construir_prompt_goles
from app.agents.prompts.resultado import construir_prompt_resultado
from app.agents.prompts.tarjetas import construir_prompt_tarjetas
from app.agents.types import SpecialistDomain

PROMPT_VERSION = "v3.0"


def construir_prompt_especialista(
    dominio: SpecialistDomain,
    paquete_dominio: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str = "",
) -> str:
    """Despacha al template versionado del especialista de dominio solicitado."""
    if dominio == "resultado":
        return construir_prompt_resultado(
            paquete_dominio,
            perfil=perfil,
            regla_perfil=regla_perfil,
            instruccion=instruccion,
        )
    if dominio == "goles":
        return construir_prompt_goles(
            paquete_dominio,
            perfil=perfil,
            regla_perfil=regla_perfil,
            instruccion=instruccion,
        )
    if dominio == "corners":
        return construir_prompt_corners(
            paquete_dominio,
            perfil=perfil,
            regla_perfil=regla_perfil,
            instruccion=instruccion,
        )
    return construir_prompt_tarjetas(
        paquete_dominio,
        perfil=perfil,
        regla_perfil=regla_perfil,
        instruccion=instruccion,
    )


__all__ = [
    "PROMPT_VERSION",
    "construir_prompt_especialista",
    "construir_prompt_juez",
]
