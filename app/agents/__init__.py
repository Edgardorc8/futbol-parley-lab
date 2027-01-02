"""Arquitectura Multi-Agente Modular V4 (7 Especialistas 1:1 + Filtro Duro + Juez Escéptico)."""
from __future__ import annotations

from app.agents.context_builder import (
    dominio_de_opcion,
    extraer_alternativas_por_partido,
    filtrar_dossier_por_dominio,
)
from app.agents.critic_judge import (
    aplicar_reemplazos_juez,
    ejecutar_juez_esceptico,
    promover_respaldo_tras_veto,
)
from app.agents.guardrails import (
    construir_combinada_optima,
    evaluar_filtro_perfil,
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
    "dominio_de_opcion",
    "ejecutar_especialistas_en_paralelo",
    "ejecutar_juez_esceptico",
    "evaluar_filtro_perfil",
    "extraer_alternativas_por_partido",
    "filtrar_dossier_por_dominio",
    "promover_respaldo_tras_veto",
    "seleccionar_mejor_pick_estrella",
]
