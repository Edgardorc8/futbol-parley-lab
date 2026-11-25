# Plan de Análisis e Implementación — Integración Definitiva V2 (`main`) + V3 (`v3-desarrollo`)

Copia de trabajo en el repositorio del plan de unificación entre `main` y `v3-desarrollo`.

## 1. Qué rescatamos de `main` (V2)
1. **Partidos agrupados por Liga con logos oficiales (`LIGA_LOGO_ID` + `ligaIco` de ESPN).**
2. **Historial y Acierto unificado con ESPN:**
   - Resumen de **qué pegamos hoy** (ganados/perdidos del día + qué mercado rindió mejor hoy, ej. Under vs Over vs BTTS).
   - **Calendario mensual clicable (`por_fecha`)** verde/rojo por rendimiento diario + botón **`⟳ Verificar ESPN`**.
   - **Diagnóstico por Mercado (IC 95% Wilson)** (`por_mercado`: Over 1.5/2.5, Under 2.5/3.5, BTTS, Doble Oportunidad, Hándicap +1.5, Ganador 2G).
   - **Picks agrupados por partido** (`<details>` con marcador real y conteo `G/P`).
3. **Criterio simple y coherente de picks:** `PICK DURO` >= 62% con cuota útil (`1.30–2.40`), `COMBINADA 1` sólida (`prob >= 58%`, cuotas `1.25–2.20`, ajuste `0.92^(k-1)`) y `COMBINADA 2` realista (`prob >= 45%`, cuotas `1.50–3.20`).

## 2. Qué conservamos de `v3-desarrollo` (V3)
1. Diseño oscuro moderno + Constructor Bet Slip (banca canónica + cap 5%).
2. Filtros rápidos estilo NBA (`Mejor del Modelo`, `Mayor Probabilidad`, `Ganador 1X2`, `Doble Oportunidad`, `Mejores Over`, `Mejores Under`, `Ambos Marcan`, `Hándicaps`).
3. Modal limpio (`Ver por qué`) con lectura natural, estadio, **alineaciones y formaciones reales de ESPN ($0)** y tabla rápida por tipo de apuesta.
4. Todo el backend V3 intacto (`motor.py`, `historial.py`, `gestion_riesgo.py`, `observacion_operativa.py`, `enriquecimiento_api.py`) y los módulos técnicos (`Universo Analítico`, `Diagnóstico`, `Observación Operativa`, `Editor CSV`).

## 3. Fases de Implementación
- **Fase 1 (`centro_pronosticos.py`):** ajustar umbrales de `PICK DURO` (>=62%, cuota 1.30–2.40), `COMBINADA 1` (sólida con ajuste `0.92^(k-1)`) y `COMBINADA 2` (alternativa realista).
- **Fase 2 (`static/index.html`):** restaurar `LIGA_LOGO_ID` y agrupar las tarjetas del Centro de Pronósticos por liga con sus logos oficiales.
- **Fase 3 (`static/index.html` + `server.py`):** restaurar calendario mensual clicable, resumen "qué pegamos hoy", botón `⟳ Verificar ESPN`, Diagnóstico por Mercado (IC 95% Wilson) y bloques `<details>` por partido junto al CLV.
- **Fase 4:** pruebas de regresión completas y verificación en vivo sin alterar `historial.db` ni `motor.py`/`gestion_riesgo.py`.
