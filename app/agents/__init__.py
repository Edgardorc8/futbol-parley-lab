"""Arquitectura Multi-Agente Modular (Orchestrator–Workers + Critic Judge) de Fútbol Parley Lab."""
from __future__ import annotations

from app.agents.context_builder import (
    extraer_alternativas_por_partido,
    filtrar_dossier_por_dominio,
)
from app.agents.critic_judge import aplicar_reemplazos_juez, ejecutar_juez_esceptico
from app.agents.guardrails import (
    construir_combinada_optima,
    seleccionar_mejor_pick_estrella,
)
from app.agents.prompts import PROMPT_VERSION
from app.agents.specialists import ejecutar_especialistas_en_paralelo
from app.agents.types import (
    DOMINIOS_ESPECIALISTAS,
    FAMILY_TO_DOMAIN,
    PROFILE_TO_DOMAINS,
    SpecialistDomain,
)

__all__ = [
    "DOMINIOS_ESPECIALISTAS",
    "FAMILY_TO_DOMAIN",
    "PROFILE_TO_DOMAINS",
    "PROMPT_VERSION",
    "SpecialistDomain",
    "aplicar_reemplazos_juez",
    "construir_combinada_optima",
    "ejecutar_especialistas_en_paralelo",
    "ejecutar_juez_esceptico",
    "extraer_alternativas_por_partido",
    "filtrar_dossier_por_dominio",
    "seleccionar_mejor_pick_estrella",
]
