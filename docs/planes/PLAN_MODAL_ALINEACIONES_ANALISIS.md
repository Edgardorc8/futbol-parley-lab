# Plan de Implementación — Modal Enriquecido: Alineaciones, Figuras Clave y Análisis Profundo ($0)

Copia de trabajo en el repositorio del plan para enriquecer el modal de partidos.

## 1. Fuentes recomendadas ($0 permanente)
1. **ESPN `summary` ampliado + Último XI oficial ($0 sin clave):**
   - `rosters` confirmados (<1h antes del inicio) o **Último XI oficial + Formación** del partido anterior desde `lastFiveGames` (con caché SQLite 24h y etiqueta `ULTIMO_XI_REFERENCIA`).
   - `leaders`: goleadores y asistidores reales del torneo (verificado hoy en `ATM vs VFK`: *Marcos Llorente, Julián Álvarez, Zlatko Tripic*).
   - `gameInfo`: estadio y árbitro.
2. **`football-data.org` v4 ($0 con clave gratuita):** tabla general/local/visita y plantillas en 12 ligas top.
3. **Capa opcional de redacción IA (`GEMINI_API_KEY` en `.env`):** redacta análisis natural basado exclusivamente en datos verificados con caché por partido y fallback determinista.

## 2. Fases
- **Fase 1 (`enriquecimiento_api.py`):** extraer `leaders`, titulares por línea (`POR/DEF/MED/DEL`) y fallback al **Último XI oficial** con caché persistente.
- **Fase 2 (`centro_pronosticos.py`):** enriquecer la lectura del partido con figuras clave, choque de formaciones y contexto local/visita.
- **Fase 3 (`static/index.html`):** renderizar el bloque visual de alineaciones (2 columnas Local vs Visita), figuras destacadas y corregir `Ref. @...` (sin botón `+` en cuotas no directas).
- **Fase 4:** pruebas en vivo sobre partidos futuros reales + regresión completa.
