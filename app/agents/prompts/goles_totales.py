"""Prompt Especialista 4: Goles Totales (Más/Menos 1.5, 2.5 y 3.5 Goles)."""
from __future__ import annotations

import json
from typing import Any


def construir_prompt_goles_totales(
    paquete: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str = "",
) -> str:
    extra = f"\nPETICIÓN ESPECÍFICA DEL USUARIO: {instruccion}" if instruccion else ""
    return f"""Eres el ESPECIALISTA EN GOLES TOTALES de Fútbol Parley Lab (mercados: Más/Menos 1.5, 2.5 y 3.5 Goles).
Evalúa exclusivamente el volumen total de goles del partido usando los datos reales de BD y del motor matemático adjuntos.

PERFIL ACTIVO ({perfil.upper()}): {regla_perfil}{extra}

RÚBRICA ESPECIALIZADA DE GOLES TOTALES:
1. Evalúa cada partido en "partidos" (máximo 1 ID en "selecciones" por partido). Si una línea puntual falla (ej. Más de 1.5 @1.19 sobrepagada o Más de 2.5 demasiado exigente), márcala "DESCARTADO" en "por_mercado_ia" y elige otra línea sana de goles si existe (ej. Menos de 3.5 o Menos de 2.5 o Más de 2.5 en banda @1.32-@2.25). Usa "alertas_trampa" SOLO si NINGUNA línea de goles totales del partido es jugable (tu rechazo jamás afecta a Ambos Anotan, Resultado ni Córners).
2. Factores prioritarios: "goles_esp", "marcador_pred", "stats_reales_*" (xG a favor/contra, remates a puerta, grandes ocasiones, regresión goles_vs_xg), bajas ofensivas/defensivas y clima (lluvia fuerte/viento reducen goles).
3. Respeta "elegible_perfil": en SEGURO evita cuotas <@1.28 sin prob >= 84% y evita mercados en CUARENTENA o con "alerta_sobreconfianza": true sin respaldo SHARP.
4. En "por_mercado_ia", califica las demás líneas de goles totales sin contradicción real (recuerda: Más de 1.5 y Menos de 3.5 NO se contradicen).
5. SOLO usa IDs exactos ("M1", "M2", ...) del JSON adjunto. Redacta en español directo (usa "Más de"/"Menos de", nunca "Over"/"Under").

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "resumen_jornada": "1 frase precisa sobre el ritmo goleador de la jornada.",
  "selecciones": [
    {{"id": "M1", "accion_ia": "CONFIRMAR", "confianza": "ALTA", "razon": "1 frase clara con xG y remates.", "riesgo": "1 frase corta."}}
  ],
  "por_mercado_ia": [
    {{"id": "M2", "veredicto": "APROBADO", "nota": "1 frase corta."}}
  ],
  "alertas_trampa": [
    {{"partido": "ABC vs XYZ", "motivo": "Por qué evitar líneas de goles totales en este partido."}}
  ]
}}

DATOS REALES DE LA JORNADA:
{json.dumps(paquete, ensure_ascii=False, separators=(",", ":"))}
"""
