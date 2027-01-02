#!/usr/bin/env python3
"""Fusión aditiva e idempotente de tablas analíticas desde SQLite local (`historial.db`) hacia PostgreSQL 16.

GARANTÍAS DE SEGURIDAD:
- NO toca `users`, `subscriptions`, `payment_records`, `tickets`, `refresh_tokens`, `ai_chat_*` ni `referrals`.
- NO sobrescribe picks ya liquidados ni snapshots existentes en producción (`ON CONFLICT DO NOTHING` / solo
  actualiza resultado en `picks` si en PostgreSQL seguía en `PENDIENTE` y en SQLite ya fue liquidado).
- Omite `id` (usa `BIGINT IDENTITY` de PostgreSQL) y limpia FKs locales (`user_id = NULL`, `prediccion_captura_id = NULL`).
- Refresca `mv_rendimiento_liga_mercado` y recalcula `calibracion_modelo_mercado` al finalizar.

Uso dentro del contenedor del VPS:
    python scripts/fusionar_analitica_sqlite_a_postgres.py --sqlite backups/local_import.db
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

import psycopg

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.migrar_sqlite_a_postgres import (  # noqa: E402
    BOOL_COLS,
    DATE_COLS,
    JSON_COLS,
    NOT_NULL_EMPTY_STR_DEFAULTS,
    TS_COLS,
    _norm_bool,
    _norm_date,
    _norm_json,
    _norm_ts,
)


def _pg_cols(pg: psycopg.Connection, tabla: str) -> set[str]:
    rows = pg.execute(
        """SELECT column_name
           FROM information_schema.columns
           WHERE table_schema = 'public' AND table_name = %s""",
        (tabla,),
    ).fetchall()
    return {str(r[0]) for r in rows}


def _sqlite_cols(sq: sqlite3.Connection, tabla: str) -> list[str]:
    return [str(r[1]) for r in sq.execute(f'PRAGMA table_info("{tabla}")').fetchall()]


def _sanitizar_fila(tabla: str, row: dict[str, Any], cols: list[str]) -> tuple[Any, ...]:
    b_cols = BOOL_COLS.get(tabla, set())
    j_cols = JSON_COLS.get(tabla, {})
    d_cols = DATE_COLS.get(tabla, set())
    t_cols = TS_COLS.get(tabla, set())
    empty_nn = NOT_NULL_EMPTY_STR_DEFAULTS.get(tabla, set())

    vals: list[Any] = []
    for col in cols:
        v = row.get(col)
        if col in b_cols:
            v = _norm_bool(v)
        elif col in j_cols:
            v = _norm_json(v, j_cols[col])
        elif col in d_cols:
            v = _norm_date(v)
        elif col in t_cols:
            v = _norm_ts(v)
        elif col in empty_nn and v is None:
            v = ""

        # Limpiezas para respetar CHECKs estrictos de PostgreSQL V2
        if tabla == "picks":
            if col in ("cuota", "cuota_apertura", "cuota_cierre", "cuota_ejecutable", "cuota_tomada"):
                if v is not None and float(v) < 1.0:
                    v = None
            elif col in ("prob_real", "prob_mercado_novig", "prob_entrada_novig", "prob_cierre_novig"):
                if v is not None and not (0.0 <= float(v) <= 1.0):
                    v = None
            elif (
                col in ("stake_asignado", "stake_teorico", "stake_aprobado", "importe_devuelto")
                and v is not None
                and float(v) < 0.0
            ):
                v = None
        elif tabla == "agente_picks":
            if col == "cuota" and (v is None or float(v) < 1.0):
                v = 1.01
            elif col == "probabilidad" and v is not None and not (0.0 <= float(v) <= 1.0):
                v = None
        elif tabla == "odds_snapshots":
            if col == "cuota" and (v is None or float(v) < 1.0):
                v = None
        elif tabla == "evento_estadisticas_reales":
            if col == "fecha":
                v = _norm_date(v)
            elif col in ("created_at", "updated_at", "captured_at"):
                v = _norm_ts(v)

        vals.append(v)
    return tuple(vals)


def fusionar_picks(sq: sqlite3.Connection, pg: psycopg.Connection) -> tuple[int, int]:
    pg_c = _pg_cols(pg, "picks")
    omitir = {"id", "prediccion_captura_id", "evento_id", "created_at"}
    cols = [c for c in _sqlite_cols(sq, "picks") if c in pg_c and c not in omitir]
    col_sql = ", ".join(f'"{c}"' for c in cols)
    ph_sql = ", ".join(["%s"] * len(cols))

    sql = f"""
        INSERT INTO picks ({col_sql})
        VALUES ({ph_sql})
        ON CONFLICT (fecha, game_id, mercado, seleccion, linea_clave) DO UPDATE SET
            resultado = EXCLUDED.resultado,
            marcador = EXCLUDED.marcador,
            beneficio_neto = EXCLUDED.beneficio_neto,
            importe_devuelto = EXCLUDED.importe_devuelto,
            fraccion_ganada = EXCLUDED.fraccion_ganada,
            fraccion_perdida = EXCLUDED.fraccion_perdida,
            fraccion_devuelta = EXCLUDED.fraccion_devuelta,
            fuente_resultado = EXCLUDED.fuente_resultado,
            liquidado_at = EXCLUDED.liquidado_at
        WHERE UPPER(COALESCE(picks.resultado, 'PENDIENTE')) = 'PENDIENTE'
          AND UPPER(COALESCE(EXCLUDED.resultado, 'PENDIENTE')) IN ('GANADA', 'PERDIDA', 'PUSH', 'MEDIA_GANADA', 'MEDIA_PERDIDA')
    """
    rows = sq.execute("SELECT * FROM picks WHERE fecha IS NOT NULL AND game_id IS NOT NULL AND mercado IS NOT NULL AND seleccion IS NOT NULL").fetchall()
    afectados = 0
    omitidos = 0
    for r in rows:
        rd = dict(r)
        if not _norm_date(rd.get("fecha")):
            omitidos += 1
            continue
        vals = _sanitizar_fila("picks", rd, cols)
        try:
            with pg.transaction():
                cur = pg.execute(sql, vals)
                afectados += int(cur.rowcount or 0)
        except Exception:
            omitidos += 1
    return afectados, omitidos


def fusionar_agente_picks(sq: sqlite3.Connection, pg: psycopg.Connection) -> tuple[int, int]:
    pg_c = _pg_cols(pg, "agente_picks")
    omitir = {"id", "user_id", "evento_id"}
    cols = [c for c in _sqlite_cols(sq, "agente_picks") if c in pg_c and c not in omitir]
    col_sql = ", ".join(f'"{c}"' for c in cols)
    ph_sql = ", ".join(["%s"] * len(cols))

    sql = f"""
        INSERT INTO agente_picks ({col_sql})
        VALUES ({ph_sql})
        ON CONFLICT (fecha, game_id, mercado, seleccion, perfil) DO UPDATE SET
            resultado = EXCLUDED.resultado,
            marcador = EXCLUDED.marcador,
            beneficio_u = EXCLUDED.beneficio_u,
            liquidado_at = EXCLUDED.liquidado_at
        WHERE UPPER(COALESCE(agente_picks.resultado, 'PENDIENTE')) = 'PENDIENTE'
          AND UPPER(COALESCE(EXCLUDED.resultado, 'PENDIENTE')) IN ('GANADA', 'PERDIDA', 'PUSH')
    """
    rows = sq.execute("SELECT * FROM agente_picks WHERE fecha IS NOT NULL AND game_id IS NOT NULL").fetchall()
    afectados = 0
    omitidos = 0
    for r in rows:
        rd = dict(r)
        if not _norm_date(rd.get("fecha")):
            omitidos += 1
            continue
        vals = _sanitizar_fila("agente_picks", rd, cols)
        try:
            with pg.transaction():
                cur = pg.execute(sql, vals)
                afectados += int(cur.rowcount or 0)
        except Exception:
            omitidos += 1
    return afectados, omitidos


def fusionar_stats_reales(sq: sqlite3.Connection, pg: psycopg.Connection) -> tuple[int, int]:
    pg_c = _pg_cols(pg, "evento_estadisticas_reales")
    omitir = {"id", "created_at", "updated_at"}
    cols = [c for c in _sqlite_cols(sq, "evento_estadisticas_reales") if c in pg_c and c not in omitir]
    if not cols:
        return 0, 0
    col_sql = ", ".join(f'"{c}"' for c in cols)
    ph_sql = ", ".join(["%s"] * len(cols))
    sql = f"""
        INSERT INTO evento_estadisticas_reales ({col_sql})
        VALUES ({ph_sql})
        ON CONFLICT (fecha, game_id) DO NOTHING
    """
    rows = sq.execute("SELECT * FROM evento_estadisticas_reales WHERE fecha IS NOT NULL AND game_id IS NOT NULL").fetchall()
    afectados = 0
    omitidos = 0
    for r in rows:
        rd = dict(r)
        if not _norm_date(rd.get("fecha")):
            omitidos += 1
            continue
        vals = _sanitizar_fila("evento_estadisticas_reales", rd, cols)
        try:
            with pg.transaction():
                cur = pg.execute(sql, vals)
                afectados += int(cur.rowcount or 0)
        except Exception:
            omitidos += 1
    return afectados, omitidos


def fusionar_odds_historicas(sq: sqlite3.Connection, pg: psycopg.Connection, *, antes_de: str = "2026-12-20") -> tuple[int, int]:
    pg_c = _pg_cols(pg, "odds_snapshots")
    omitir = {"id", "ml_home", "ml_draw", "ml_away", "total_line", "evento_id"}
    cols = [c for c in _sqlite_cols(sq, "odds_snapshots") if c in pg_c and c not in omitir]
    col_sql = ", ".join(f'"{c}"' for c in cols)
    ph_sql = ", ".join(["%s"] * len(cols))
    sql = f"""
        INSERT INTO odds_snapshots ({col_sql})
        VALUES ({ph_sql})
        ON CONFLICT DO NOTHING
    """
    rows = sq.execute(
        """SELECT * FROM odds_snapshots
           WHERE mercado IS NOT NULL AND cuota IS NOT NULL AND cuota >= 1.0
             AND fecha IS NOT NULL AND fecha < ?""",
        (antes_de,),
    ).fetchall()
    insertados = 0
    omitidos = 0
    batch: list[tuple[Any, ...]] = []
    for r in rows:
        rd = dict(r)
        if not _norm_date(rd.get("fecha")):
            omitidos += 1
            continue
        vals = _sanitizar_fila("odds_snapshots", rd, cols)
        batch.append(vals)
        if len(batch) >= 500:
            try:
                with pg.transaction(), pg.cursor() as cur:
                    cur.executemany(sql, batch)
                    insertados += max(0, int(cur.rowcount or 0))
            except Exception:
                for one in batch:
                    try:
                        with pg.transaction():
                            cur = pg.execute(sql, one)
                            insertados += int(cur.rowcount or 0)
                    except Exception:
                        omitidos += 1
            batch.clear()
    if batch:
        try:
            with pg.transaction(), pg.cursor() as cur:
                cur.executemany(sql, batch)
                insertados += max(0, int(cur.rowcount or 0))
        except Exception:
            for one in batch:
                try:
                    with pg.transaction():
                        cur = pg.execute(sql, one)
                        insertados += int(cur.rowcount or 0)
                except Exception:
                    omitidos += 1
    return insertados, omitidos


def main() -> None:
    ap = argparse.ArgumentParser(description="Fusión aditiva de analítica SQLite -> PostgreSQL 16")
    ap.add_argument("--sqlite", required=True, help="Ruta del archivo historial.db a importar")
    ap.add_argument("--pg-dsn", default=os.getenv("DATABASE_URL", ""), help="DSN PostgreSQL (default: DATABASE_URL)")
    ap.add_argument("--odds-antes-de", default="2026-12-20", help="Importar odds_snapshots anteriores a esta fecha")
    args = ap.parse_args()

    if not args.pg_dsn:
        raise SystemExit("ERROR: Falta --pg-dsn o variable de entorno DATABASE_URL")

    sq_path = Path(args.sqlite).resolve()
    if not sq_path.exists():
        raise SystemExit(f"ERROR: No existe el archivo SQLite: {sq_path}")

    sq = sqlite3.connect(f"file:{sq_path}?mode=ro", uri=True)
    sq.row_factory = sqlite3.Row

    with psycopg.connect(args.pg_dsn, autocommit=True) as pg:
        p_ok, p_skip = fusionar_picks(sq, pg)
        print(f"[MERGE] picks: +{p_ok} insertados/actualizados ({p_skip} omitidos)")

        a_ok, a_skip = fusionar_agente_picks(sq, pg)
        print(f"[MERGE] agente_picks: +{a_ok} insertados/actualizados ({a_skip} omitidos)")

        s_ok, s_skip = fusionar_stats_reales(sq, pg)
        print(f"[MERGE] evento_estadisticas_reales: +{s_ok} insertados ({s_skip} omitidos)")

        o_ok, o_skip = fusionar_odds_historicas(sq, pg, antes_de=args.odds_antes_de)
        print(f"[MERGE] odds_snapshots (< {args.odds_antes_de}): +{o_ok} insertados ({o_skip} omitidos)")

        try:
            pg.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_rendimiento_liga_mercado")
            print("[MERGE] mv_rendimiento_liga_mercado refrescada (CONCURRENTLY)")
        except Exception:
            try:
                pg.execute("REFRESH MATERIALIZED VIEW mv_rendimiento_liga_mercado")
                print("[MERGE] mv_rendimiento_liga_mercado refrescada")
            except Exception as exc_mv:
                print(f"[MERGE] Aviso refrescando MV: {exc_mv}")

    sq.close()

    from app.services.calibration_service import CalibrationService

    cal = CalibrationService()
    res_cal = cal.recalcular_calibracion_mercados(ventana_dias=90)
    ev_cal = cal.evaluar_impacto_calibracion(ventana_dias=90)
    print(f"[MERGE] Calibración recalculada: combinaciones={res_cal.get('combinaciones_actualizadas')}")
    print(f"[MERGE] Impacto Brier/LogLoss PG16: {ev_cal}")


if __name__ == "__main__":
    main()
