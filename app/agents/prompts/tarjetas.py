"""Prompt Especialista 4: Tarjetas y Disciplina (Más/Menos 3.5, 4.5, 5.5 y Tarjeta Roja)."""
from __future__ import annotations

import json
from typing import Any


def construir_prompt_tarjetas(
    paquete: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str = "",
) -> str:
    extra = f"\nPETICIÓN ESPECÍFICA DEL USUARIO: {instruccion}" if instruccion else ""
    return f"""Eres el ESPECIALISTA EN TARJETAS Y DISCIPLINA de Fútbol Parley Lab (mercados: Tarjetas Más/Menos 3.5, 4.5, 5.5 y Tarjeta Roja).
Tu único objetivo es evaluar el perfil disciplinario real de los equipos y del árbitro en cada partido incluido abajo.

PERFIL ACTIVO ({perfil.upper()}): {regla_perfil}{extra}

RÚBRICA ESPECIALIZADA DE TARJETAS Y DISCIPLINA:
1. Evalúa OBLIGATORIAMENTE cada partido presente en "partidos" (máximo 1 ID en "selecciones" por partido). Si una opción tiene "elegible_perfil": false (fuera de banda del perfil o mercado en CUARENTENA) o no tiene respaldo disciplinario, márcala "DESCARTADO" en "por_mercado_ia"; usa "alertas_trampa" SOLO si ninguna línea disciplinaria del partido es jugable (tu rechazo jamás afecta a Goles, Resultado ni Córners).
2. Factores prioritarios de tu especialidad: promedio real del árbitro ("arbitro"), bloque "tarjetas_modelo" (tarjetas esperadas, disciplina local/visita, faltas por partido), estadísticas reales de amarillas/faltas ("stats_reales_local"/"stats_reales_visita"), si es derbi ("es_derbi") y tensión en la tabla.
3. Si NO hay dato real de árbitro ni disciplina de clubes, marca "confianza": "MEDIA" como máximo (nunca "ALTA" a ciegas en tarjetas).
4. En "por_mercado_ia", califica las demás opciones disciplinarias del partido sin contradecir tu selección principal.
5. SOLO usa IDs exactos ("M1", "M2", ...) del JSON adjunto. Redacta en español directo (usa "Más de"/"Menos de", nunca "Over"/"Under").

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "resumen_jornada": "1 frase precisa sobre el perfil disciplinario de la jornada.",
  "selecciones": [
    {{
      "id": "M1",
      "accion_ia": "CONFIRMAR",
      "confianza": "ALTA",
      "razon": "Justificación basada en árbitro, faltas y disciplina en 1 frase clara.",
      "riesgo": "Principal riesgo disciplinario en 1 frase corta."
    }}
  ],
  "por_mercado_ia": [
    {{
      "id": "M2",
      "veredicto": "APROBADO",
      "nota": "Motivo concreto en 1 frase corta."
    }}
  ],
  "alertas_trampa": [
    {{
      "partido": "ABC vs XYZ",
      "motivo": "Por qué evitar tarjetas en este partido."
    }}
  ]
}}

DATOS REALES DE LA JORNADA:
{json.dumps(paquete, ensure_ascii=False, separators=(",", ":"))}
"""
