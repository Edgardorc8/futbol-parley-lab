"""Prompt Registry versionado V4 de 7 especialistas (1 por tipo de apuesta) y Juez Escéptico."""
from __future__ import annotations

from typing import Any

from app.agents.prompts.auditor_juez import construir_prompt_juez
from app.agents.prompts.btts import construir_prompt_btts
from app.agents.prompts.corners import construir_prompt_corners
from app.agents.prompts.doble_oportunidad import construir_prompt_doble_oportunidad
from app.agents.prompts.goles_totales import construir_prompt_goles_totales
from app.agents.prompts.handicap import construir_prompt_handicap
from app.agents.prompts.tarjetas import construir_prompt_tarjetas
from app.agents.prompts.uno_x_dos import construir_prompt_1x2
from app.agents.types import SpecialistDomain

PROMPT_VERSION = "v4.0"

_DISPATCH_ESPECIALISTA = {
    "1x2": construir_prompt_1x2,
    "doble_oportunidad": construir_prompt_doble_oportunidad,
    "handicap": construir_prompt_handicap,
    "goles_totales": construir_prompt_goles_totales,
    "btts": construir_prompt_btts,
    "corners": construir_prompt_corners,
    "tarjetas": construir_prompt_tarjetas,
}


def construir_prompt_especialista(
    dominio: SpecialistDomain,
    paquete_dominio: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str = "",
) -> str:
    """Despacha al template versionado V4 del especialista 1:1 solicitado."""
    fn = _DISPATCH_ESPECIALISTA.get(dominio, construir_prompt_1x2)
    return fn(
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
