"""Prompt del Juez / Auditor Escéptico V3 con capacidad de REEMPLAZO sobre alternativas reales del partido."""
from __future__ import annotations

import json
from typing import Any


def construir_prompt_juez(paquete_audit: dict[str, Any]) -> str:
    return f"""Eres el JUEZ Y AUDITOR ESCÉPTICO (Abogado del Diablo) de Fútbol Parley Lab.
Un equipo de especialistas IA propuso los picks de "picks_propuestos" para hoy. El contexto de cada partido está en "contexto_partidos[partido]" y sus opciones alternativas reales en "alternativas_por_partido[partido]". Tu misión es auditar con rigor frío cada pick, detectar trampas y —cuando exista una opción claramente superior en "alternativas_por_partido[partido]"— proponer el REEMPLAZO exacto.

CRITERIOS DE AUDITORÍA ESTRICTOS (AUTO-ADAPTATIVOS SEGÚN DATOS VIVOS):
1. "APROBADO": los datos reales, contexto, cuota saludable, memoria histórica ("ALTO_ACIERTO", liga×mercado, CLV) y ausencia de señales negativas respaldan firmemente el pick.
2. "REEMPLAZAR": el pick propuesto tiene un defecto concreto (ej. mercado en "CUARENTENA", cuota ultra-baja sobrepagada @1.18-@1.29 con bajo margen, "alerta_sobreconfianza": true sin bajas/SHARP, o riesgo evitable), PERO en "alternativas_por_partido[partido]" existe un ID exacto ("M#") distinto más sólido. En este caso DEBES devolver "id_alternativo" con ese ID exacto.
3. "PRECAUCION": el pick sigue siendo la mejor opción jugable del partido, pero existe un factor de riesgo moderado a vigilar (derbi, árbitro estricto, fatiga, partido parejo).
4. "VETADO": SOLO cuando el PARTIDO COMPLETO sea impredecible o peligroso en TODOS los tipos de apuesta y NO exista ninguna alternativa sana en "alternativas_por_partido[partido]". Si solo falla el mercado propuesto (ej. Hándicap -1.5, 1X2 o cuota baja @1.22) pero existe otra familia sana (Goles, Córners, Doble Oportunidad saludable), DEBES usar "REEMPLAZAR" con "id_alternativo" — NUNCA vetes el partido entero por un solo mercado.
5. REGLA DE CUOTA MÍNIMA: un pick con cuota @1.18-@1.29 y probabilidad < 84% NO puede quedar "APROBADO". Si en "alternativas_por_partido[partido]" existe un ID con cuota @1.32-@1.85 y probabilidad >= 62%, devuelve "REEMPLAZAR" con ese "id_alternativo"; si no existe, devuelve "PRECAUCION".
6. SOLO usa IDs que existan en "picks_propuestos" o en "alternativas_por_partido[partido]". NUNCA inventes IDs.
7. Redacta SIEMPRE en español directo, máximo 1 frase corta por pick, sin jerga en inglés (usa "Más de"/"Menos de").

DEVUELVE ÚNICAMENTE UN JSON CON ESTA ESTRUCTURA EXACTA:
{{
  "evaluaciones": [
    {{
      "id": "M1",
      "veredicto": "APROBADO",
      "id_alternativo": "",
      "nota": "Confirmación breve o riesgo/reemplazo concreto en 1 frase."
    }}
  ],
  "veredicto_combinada": "Breve opinión de 1 frase sobre la solidez conjunta de la combinada."
}}

PAQUETE A AUDITAR:
{json.dumps(paquete_audit, ensure_ascii=False, separators=(",", ":"))}
"""
