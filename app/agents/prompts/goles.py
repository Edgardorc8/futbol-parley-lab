"""Prompt Especialista 2: Goles y Ambos Anotan (Más/Menos 1.5, 2.5, 3.5 y BTTS)."""
from __future__ import annotations

import json
from typing import Any


def construir_prompt_goles(
    paquete: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str = "",
) -> str:
    extra = f"\nPETICIÓN ESPECÍFICA DEL USUARIO: {instruccion}" if instruccion else ""
    return f"""Eres el ESPECIALISTA EN GOLES Y AMBOS ANOTAN de Fútbol Parley Lab (mercados: Más/Menos 1.5, 2.5, 3.5 y Ambos Anotan).
Tu único objetivo es evaluar con rigor cuantitativo el ritmo ofensivo y defensivo de cada partido incluido abajo.

PERFIL ACTIVO ({perfil.upper()}): {regla_perfil}{extra}

RÚBRICA ESPECIALIZADA DE GOLES Y AMBOS ANOTAN:
1. Evalúa OBLIGATORIAMENTE cada partido presente en "partidos" (máximo 1 ID en "selecciones" por partido). Si solo una línea concreta es mala (ej. Ambos Anotan o Más de 1.5 @1.19), márcala "DESCARTADO" en "por_mercado_ia" y elige otra línea sana de goles si existe (ej. Menos de 3.5 o Más de 2.5); usa "alertas_trampa" SOLO si NINGUNA línea de goles/BTTS del partido es jugable (tu rechazo aplica solo a goles, no a resultado ni córners).
2. Factores prioritarios de tu especialidad: goles esperados ("goles_esp"), marcador proyectado ("marcador_pred"), estadísticas reales recientes ("stats_reales_local"/"stats_reales_visita": xG a favor/contra, remates a puerta, grandes ocasiones), bajas de delanteros o centrales clave, clima adverso (lluvia intensa o viento fuerte reducen goles) y rachas anotadoras.
3. Detecta regresión: si un equipo anota mucho más de lo que genera en xG real o tiene bajas ofensivas clave, evita líneas agresivas de Más de 2.5; si ambos equipos conceden grandes ocasiones, prioriza Más de 2.5 o Ambos Anotan.
4. Regla de cuotas bajas: evita elegir Más de 1.5 a cuotas @1.18-@1.28 si existe Más de 2.5 o Menos de 3.5 en banda @1.40-@1.85 con respaldo sólido y menor riesgo de pagar demasiado margen.
5. Respeta "alerta_sobreconfianza": si una opción supera al mercado sin margen por más de +15pp sin bajas/SHARP que lo expliquen, sé escéptico y busca una línea más segura.
6. En "por_mercado_ia", califica las demás líneas de goles del partido ("APROBADO", "PRECAUCION" o "DESCARTADO") sin contradecir tu selección principal.
7. SOLO usa IDs exactos ("M1", "M2", ...) del JSON adjunto. Redacta en español directo (usa "Más de"/"Menos de", nunca "Over"/"Under").

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "resumen_jornada": "1 frase precisa sobre el perfil goleador de la jornada.",
  "selecciones": [
    {{
      "id": "M1",
      "accion_ia": "CONFIRMAR",
      "confianza": "ALTA",
      "razon": "Justificación de goles/xG/remates en 1 frase clara.",
      "riesgo": "Principal riesgo goleador en 1 frase corta."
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
      "motivo": "Por qué evitar el mercado de goles en este partido."
    }}
  ]
}}

DATOS REALES DE LA JORNADA:
{json.dumps(paquete, ensure_ascii=False, separators=(",", ":"))}
"""
