# Plan de Ingeniería de Software — Aislamiento Total NBA vs. Fútbol y Arquitectura Limpia del Código

Copia en el repositorio del plan de arquitectura y desacoplamiento total entre `nba-parley-lab` (puerto 8000) y `futbol-parley-lab` (puerto 8001).

## 1. Resumen de Fases
1. **Fase 1 (`infrastructure/db_guard.py` + `GET /api/health`):** blindaje de `sys.path`, anclaje estricto a `BASE_DIR` y verificación de firma de identidad `FUTBOL_PARLEY_LAB_V3` en `historial.db` para impedir cualquier cruce con `nba-parley-lab`.
2. **Fase 2 (Ordenamiento del repositorio):** mover `capturas_*` a `docs/capturas/` y `PLAN_*.md` a `docs/planes/`, dejando la raíz limpia.
3. **Fase 3 (Paquetes por capas):** organizar `api/`, `domain/`, `infrastructure/` y `audit/` manteniendo fachadas retrocompatibles en la raíz para las 21 suites de tests + `iniciar_futbol.bat` blindado.
4. **Fase 4 (`tests/test_arquitectura_aislamiento.py`):** pruebas automatizadas de aislamiento NBA vs Fútbol y regresión completa.
