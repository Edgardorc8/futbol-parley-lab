#!/usr/bin/env python3
"""ETL idempotente SQLite (historial.db) -> PostgreSQL 16 V2 (Futbol Parley Lab).

Características:
- Lee SQLite en modo solo-lectura (`mode=ro`) sin bloquear producción.
- Aplica `migrations/001_schema_postgres_v2.sql` en 2 pasos:
    1) [SECTION:TABLES] + creación automática de particiones mensuales en `odds_snapshots`.
    2) Carga ordenada por niveles FK (users en 2 pasadas para self-FK `referred_by_user_id`).
    3) Limpiezas automáticas y auditadas:
         * `picks.cuota == 0.0` -> `NULL` (evita fallo de `chk_picks_cuota`).
         * `odds_snapshots` zombi (`mercado IS NULL AND ml_home IS NULL`) -> omitidas.
         * `odds_snapshots` legacy 1X2 (`mercado IS NULL AND ml_home IS NOT NULL`) -> omitidas (o archivadas aparte).
         * Normalización segura de `BOOLEAN`, `DATE`, `TIMESTAMPTZ` y `JSONB`.
    4) Sincronización de secuencias `BIGINT IDENTITY`.
    5) [SECTION:CONSTRAINTS_AND_INDEXES]: 27 FKs (`NOT VALID` + `VALIDATE`), 19 `CHECK`s,
       índices completos (incluyendo `idx_odds_snap_dedup` con 6 cols + `COALESCE`), triggers.
    6) Verificación automática de paridad (conteos, checksums, 0 constraints sin validar,
       prueba de inmutabilidad en transacción con rollback y `EXPLAIN ANALYZE`).

Uso:
    python scripts/migrar_sqlite_a_postgres.py --sqlite backups/pre_pg.db --pg-dsn postgresql://... --truncate
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA_SQL = ROOT / "migrations" / "001_schema_postgres_v2.sql"

# Orden estricto por niveles de dependencia referencial
TABLAS_ORDEN: list[str] = [
    # Nivel 0: maestros sin FK
    "plans",
    "config_operativa",
    "auditoria_activacion",
    "errores_integracion",
    "predicciones_capturas",
    "predicciones_congeladas",
    # Nivel 1: usuarios (self-FK referred_by_user_id se actualiza en 2a pasada)
    "users",
    # Nivel 2: dependientes directos de users / plans
    "subscriptions",
    "user_risk_config",
    "user_ai_profiles",
    "refresh_tokens",
    "ai_chat_sessions",
    "payment_records",
    "referrals",
    "tickets",
    "reservas_exposicion",
    "auditoria_banca",
    "audit_admin_logs",
    "errores_sistema",
    "agente_picks",
    # Nivel 3: dependientes de Nivel 2
    "ai_chat_messages",
    "ai_usage_ledger",
    "referral_rewards",
    "picks",
    "odds_snapshots",
]

# Columnas con PK IDENTITY `id` cuya secuencia debe sincronizarse
TABLAS_CON_ID_SEQ: list[str] = [
    "users",
    "subscriptions",
    "payment_records",
    "refresh_tokens",
    "ai_chat_sessions",
    "ai_chat_messages",
    "ai_usage_ledger",
    "referrals",
    "referral_rewards",
    "tickets",
    "reservas_exposicion",
    "predicciones_capturas",
    "picks",
    "agente_picks",
    "odds_snapshots",
    "auditoria_banca",
    "auditoria_activacion",
    "audit_admin_logs",
    "errores_sistema",
    "errores_integracion",
]

BOOL_COLS: dict[str, set[str]] = {
    "plans": {"activo"},
    "tickets": {"es_activo"},
    "predicciones_capturas": {"inmutable"},
    "picks": {
        "cuota_es_real",
        "is_legacy",
        "es_recomendado",
        "cuota_es_directa",
        "cuota_es_sintetica",
        "cuota_fresca",
        "autorizado_operativo",
    },
    "odds_snapshots": {"es_valida_clv"},
}

JSON_COLS: dict[str, dict[str, str]] = {
    "plans": {"features_json": "{}"},
    "subscriptions": {"addons_json": "[]"},
    "payment_records": {"addons_solicitados_json": "[]", "reward_ids_json": "[]"},
    "user_ai_profiles": {"perfil_json": "{}"},
    "ai_chat_messages": {"picks_json": "", "combinada_json": ""},
    "tickets": {"patas_json": "[]", "piernas_estado_json": ""},
    "predicciones_capturas": {"payload_reproducible_json": "{}"},
    "predicciones_congeladas": {"card_motor_json": "{}", "veredicto_agente_json": ""},
    "picks": {"clv_fuentes_json": ""},
    "odds_snapshots": {"lados_json": ""},
    "audit_admin_logs": {"detalle_json": "{}"},
    "errores_sistema": {"contexto_json": "{}"},
}

DATE_COLS: dict[str, set[str]] = {
    "ai_chat_sessions": {"fecha_jornada"},
    "ai_usage_ledger": {"fecha"},
    "tickets": {"fecha"},
    "reservas_exposicion": {"fecha"},
    "predicciones_capturas": {"fecha_partido"},
    "predicciones_congeladas": {"fecha"},
    "picks": {"fecha"},
    "agente_picks": {"fecha"},
    "odds_snapshots": {"fecha"},
    "errores_sistema": {"fecha"},
    "errores_integracion": {"fecha"},
}

TS_COLS: dict[str, set[str]] = {
    "users": {"created_at", "updated_at", "last_login_at"},
    "subscriptions": {"starts_at", "expires_at", "updated_at"},
    "payment_records": {"reviewed_at", "created_at"},
    "user_risk_config": {"updated_at"},
    "user_ai_profiles": {"updated_at"},
    "refresh_tokens": {"expires_at", "revoked_at", "created_at"},
    "ai_chat_sessions": {"created_at", "updated_at"},
    "ai_chat_messages": {"created_at"},
    "ai_usage_ledger": {"created_at"},
    "referrals": {"qualified_at", "created_at"},
    "referral_rewards": {"created_at"},
    "tickets": {"liquidado_at"},
    "reservas_exposicion": {"created_at", "released_at"},
    "predicciones_capturas": {"inicio_iso", "prediccion_at", "cuota_captured_at"},
    "predicciones_congeladas": {"inicio_iso", "congelado_at"},
    "picks": {"cuota_captured_at", "liquidado_at", "cuota_apertura_at", "cuota_tomada_at", "cuota_cierre_at", "prediccion_at"},
    "agente_picks": {"created_at", "liquidado_at"},
    "odds_snapshots": {"captured_at", "captured_at_utc", "inicio_iso"},
    "auditoria_banca": {"created_at"},
    "auditoria_activacion": {"activacion_at", "activacion_anterior", "created_at"},
    "audit_admin_logs": {"created_at"},
    "errores_sistema": {"primera_vez_at", "ultima_vez_at"},
    "errores_integracion": {"created_at"},
    "config_operativa": {"actualizado_at"},
}

# Columnas calculadas en PostgreSQL o eliminadas (no insertar)
SKIP_COLS: dict[str, set[str]] = {
    "ai_usage_ledger": {"periodo_ym"},  # GENERATED ALWAYS AS (to_char(fecha, 'YYYY-MM')) STORED
    "odds_snapshots": {"ml_home", "ml_draw", "ml_away", "total_line"},
}

NOT_NULL_EMPTY_STR_DEFAULTS: dict[str, set[str]] = {
    "users": {"telefono"},
    "subscriptions": {"notes"},
    "payment_records": {"comprobante_nota", "rejection_reason"},
    "tickets": {"notas"},
    "picks": {"marcador", "linea_clave"},
    "agente_picks": {"marcador"},
    "errores_sistema": {"endpoint_o_vista", "stack_resumido", "nota_resolucion"},
}


def _norm_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(int(val))
    s = str(val).strip().lower()
    if s in ("1", "true", "t", "yes", "si"):
        return True
    if s in ("0", "false", "f", "no", ""):
        return False
    return bool(val)


def _norm_json(val: Any, fallback: str) -> str | None:
    if val is None or (isinstance(val, str) and not val.strip()):
        return fallback if fallback else None
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    s = str(val).strip()
    try:
        parsed = json.loads(s)
        return json.dumps(parsed, ensure_ascii=False)
    except Exception:
        return fallback if fallback else None


def _norm_date(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else None


def _norm_ts(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return f"{s}T00:00:00+00:00"
    if s.endswith("Z"):
        return s[:-1] + "+00:00"
    # Si es naive YYYY-MM-DD HH:MM:SS o YYYY-MM-DDTHH:MM:SS sin offset, asumir UTC
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?", s):
        return s.replace(" ", "T") + "+00:00"
    return s


def _split_schema_sections(sql_path: Path) -> tuple[str, str]:
    txt = sql_path.read_text(encoding="utf-8")
    m1 = "-- [SECTION:TABLES]"
    m2 = "-- [SECTION:CONSTRAINTS_AND_INDEXES]"
    if m1 not in txt or m2 not in txt:
        raise ValueError(f"El archivo {sql_path} debe contener los marcadores {m1} y {m2}")
    part1 = txt.split(m1, 1)[1].split(m2, 1)[0].strip()
    part2 = txt.split(m2, 1)[1].strip()
    return part1, part2


def _crear_particiones_odds(pg_conn: psycopg.Connection, sqlite_conn: sqlite3.Connection) -> list[str]:
    rows = sqlite_conn.execute(
        """SELECT DISTINCT substr(fecha, 1, 7) AS ym
           FROM odds_snapshots
           WHERE mercado IS NOT NULL AND fecha GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-*'
           ORDER BY ym"""
    ).fetchall()
    yms = {r[0] for r in rows if r[0]}
    # Asegurar también el mes actual y los próximos 2 meses
    hoy = dt.date.today()
    for delta_m in (0, 1, 2):
        y = hoy.year + (hoy.month - 1 + delta_m) // 12
        m = (hoy.month - 1 + delta_m) % 12 + 1
        yms.add(f"{y:04d}-{m:02d}")

    creadas: list[str] = []
    with pg_conn.cursor() as cur:
        for ym in sorted(yms):
            y, m = int(ym[:4]), int(ym[5:7])
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            pname = f"odds_snapshots_{y:04d}_{m:02d}"
            cur.execute(
                f"""CREATE TABLE IF NOT EXISTS {pname}
                    PARTITION OF odds_snapshots
                    FOR VALUES FROM ('{y:04d}-{m:02d}-01') TO ('{ny:04d}-{nm:02d}-01')"""
            )
            creadas.append(pname)
    pg_conn.commit()
    return creadas


def _pg_table_cols(pg_conn: psycopg.Connection, table: str) -> list[str]:
    with pg_conn.cursor() as cur:
        cur.execute(
            """SELECT column_name
               FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = %s
               ORDER BY ordinal_position""",
            (table,),
        )
        return [r[0] for r in cur.fetchall()]


def _migrar_tabla(
    sqlite_conn: sqlite3.Connection,
    pg_conn: psycopg.Connection,
    table: str,
    stats: dict[str, Any],
) -> None:
    sq_cols = [r[1] for r in sqlite_conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
    pg_cols = _pg_table_cols(pg_conn, table)
    skip = SKIP_COLS.get(table, set())
    target_cols = [c for c in sq_cols if c in pg_cols and c not in skip]
    if not target_cols:
        return

    b_cols = BOOL_COLS.get(table, set())
    j_cols = JSON_COLS.get(table, {})
    d_cols = DATE_COLS.get(table, set())
    ts_cols = TS_COLS.get(table, set())
    empty_str_cols = NOT_NULL_EMPTY_STR_DEFAULTS.get(table, set())

    sel_sql = f'SELECT {", ".join(f"""\"{c}\"""" for c in target_cols)} FROM "{table}"'
    if table == "odds_snapshots":
        sel_sql += " WHERE mercado IS NOT NULL"

    sq_cur = sqlite_conn.execute(sel_sql)
    placeholders = ", ".join(["%s"] * len(target_cols))
    cols_quoted = ", ".join(f'"{c}"' for c in target_cols)
    on_conflict = " ON CONFLICT DO NOTHING" if table in ("odds_snapshots", "picks", "agente_picks", "predicciones_congeladas", "plans", "config_operativa") else ""
    ins_sql = f'INSERT INTO "{table}" ({cols_quoted}) VALUES ({placeholders}){on_conflict}'

    deferred_self_refs: list[tuple[int, int]] = []
    batch: list[tuple[Any, ...]] = []
    inserted_est = 0
    cuotas_cero_norm = 0
    batch_size = 2000

    with pg_conn.cursor() as pg_cur:
        for row in sq_cur:
            vals = list(row)
            row_dict = dict(zip(target_cols, vals))

            for idx, col in enumerate(target_cols):
                v = vals[idx]
                if table == "users" and col == "referred_by_user_id" and v is not None:
                    deferred_self_refs.append((int(row_dict["id"]), int(v)))
                    v = None
                elif table == "picks" and col == "cuota" and v is not None:
                    try:
                        if float(v) == 0.0:
                            v = None
                            cuotas_cero_norm += 1
                    except Exception:
                        v = None
                elif col in b_cols:
                    v = _norm_bool(v)
                elif col in j_cols:
                    v = _norm_json(v, j_cols[col])
                elif col in d_cols:
                    v = _norm_date(v)
                elif col in ts_cols:
                    v = _norm_ts(v)
                    if v is None and col in ("created_at", "updated_at", "captured_at_utc"):
                        v = dt.datetime.now(dt.timezone.utc).isoformat()
                elif col in empty_str_cols and v is None:
                    v = ""
                vals[idx] = v

            # En odds_snapshots garantizar fecha y captured_at_utc no nulos
            if table == "odds_snapshots":
                f_idx = target_cols.index("fecha")
                ts_idx = target_cols.index("captured_at_utc")
                if not vals[f_idx]:
                    ts_src = vals[ts_idx] or ""
                    vals[f_idx] = _norm_date(ts_src) or str(dt.date.today())
                if not vals[ts_idx]:
                    vals[ts_idx] = f"{vals[f_idx]}T00:00:00+00:00"

            batch.append(tuple(vals))
            if len(batch) >= batch_size:
                pg_cur.executemany(ins_sql, batch)
                inserted_est += len(batch)
                batch.clear()

        if batch:
            pg_cur.executemany(ins_sql, batch)
            inserted_est += len(batch)
            batch.clear()

        if deferred_self_refs:
            for uid, ref_by in deferred_self_refs:
                pg_cur.execute("UPDATE users SET referred_by_user_id = %s WHERE id = %s", (ref_by, uid))

    pg_conn.commit()
    stats[table] = {"procesadas": inserted_est}
    if cuotas_cero_norm:
        stats[table]["cuotas_0_normalizadas_a_null"] = cuotas_cero_norm


def _sincronizar_secuencias(pg_conn: psycopg.Connection) -> None:
    with pg_conn.cursor() as cur:
        for t in TABLAS_CON_ID_SEQ:
            cur.execute(
                f"""SELECT setval(
                        pg_get_serial_sequence('{t}', 'id'),
                        COALESCE((SELECT MAX(id) FROM "{t}"), 1),
                        (SELECT COUNT(*) > 0 FROM "{t}")
                    )"""
            )
    pg_conn.commit()


def _verificar_paridad(sqlite_conn: sqlite3.Connection, pg_conn: psycopg.Connection) -> dict[str, Any]:
    reporte: dict[str, Any] = {"tablas": {}, "checksums": {}, "ok": True, "errores": []}

    with pg_conn.cursor(row_factory=dict_row) as pg_cur:
        for t in TABLAS_ORDEN:
            if t == "odds_snapshots":
                sq_total = sqlite_conn.execute("SELECT COUNT(*) FROM odds_snapshots").fetchone()[0]
                sq_esp = sqlite_conn.execute("SELECT COUNT(*) FROM odds_snapshots WHERE mercado IS NOT NULL").fetchone()[0]
                sq_zombi = sqlite_conn.execute("SELECT COUNT(*) FROM odds_snapshots WHERE mercado IS NULL AND ml_home IS NULL").fetchone()[0]
                sq_leg = sqlite_conn.execute("SELECT COUNT(*) FROM odds_snapshots WHERE mercado IS NULL AND ml_home IS NOT NULL").fetchone()[0]
            else:
                sq_total = sqlite_conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                sq_esp = sq_total
                sq_zombi = 0
                sq_leg = 0

            pg_cur.execute(f'SELECT COUNT(*) AS c FROM "{t}"')
            pg_cnt = int(pg_cur.fetchone()["c"])
            match = (pg_cnt == sq_esp)
            reporte["tablas"][t] = {
                "sqlite_total": sq_total,
                "sqlite_esperado_pg": sq_esp,
                "postgres": pg_cnt,
                "ok": match,
            }
            if t == "odds_snapshots":
                reporte["tablas"][t]["omitidas_zombi"] = sq_zombi
                reporte["tablas"][t]["omitidas_legacy_1x2"] = sq_leg
            if not match:
                reporte["ok"] = False
                reporte["errores"].append(f"Mismatch {t}: sqlite_esp={sq_esp} vs pg={pg_cnt}")

        # Checksums financieros y de resultados
        checksum_queries = [
            (
                "plans_precio_sum",
                "SELECT ROUND(COALESCE(SUM(precio_mensual_usd),0), 2) FROM plans",
                "SELECT ROUND(COALESCE(SUM(precio_mensual_usd),0), 2) AS v FROM plans",
            ),
            (
                "payments_monto_sum",
                "SELECT ROUND(COALESCE(SUM(monto_usd),0), 2) FROM payment_records",
                "SELECT ROUND(COALESCE(SUM(monto_usd),0), 2) AS v FROM payment_records",
            ),
            (
                "tickets_stake_ben_sum",
                "SELECT ROUND(COALESCE(SUM(stake + beneficio),0), 4) FROM tickets",
                "SELECT ROUND(COALESCE(SUM(stake + beneficio),0), 4) AS v FROM tickets",
            ),
            (
                "picks_ganadas",
                "SELECT COUNT(*) FROM picks WHERE resultado='GANADA'",
                "SELECT COUNT(*) AS v FROM picks WHERE resultado='GANADA'",
            ),
            (
                "picks_perdidas",
                "SELECT COUNT(*) FROM picks WHERE resultado='PERDIDA'",
                "SELECT COUNT(*) AS v FROM picks WHERE resultado='PERDIDA'",
            ),
            (
                "agente_beneficio_u_sum",
                "SELECT ROUND(COALESCE(SUM(beneficio_u),0), 4) FROM agente_picks",
                "SELECT ROUND(COALESCE(SUM(beneficio_u),0), 4) AS v FROM agente_picks",
            ),
        ]
        for k, sq_q, pg_q in checksum_queries:
            sv = float(sqlite_conn.execute(sq_q).fetchone()[0] or 0)
            pg_cur.execute(pg_q)
            pv = float(pg_cur.fetchone()["v"] or 0)
            ok_c = abs(sv - pv) < 1e-4
            reporte["checksums"][k] = {"sqlite": sv, "postgres": pv, "ok": ok_c}
            if not ok_c:
                reporte["ok"] = False
                reporte["errores"].append(f"Checksum {k}: sqlite={sv} vs pg={pv}")

        # Validar 0 constraints sin validar en PostgreSQL
        pg_cur.execute(
            """SELECT COUNT(*) AS inv,
                      COUNT(*) FILTER (WHERE contype='f') AS fks_tot,
                      COUNT(*) FILTER (WHERE contype='c') AS chks_tot
               FROM pg_constraint
               WHERE connamespace = 'public'::regnamespace"""
        )
        crow = pg_cur.fetchone()
        pg_cur.execute(
            "SELECT COUNT(*) AS inv FROM pg_constraint WHERE NOT convalidated AND connamespace = 'public'::regnamespace"
        )
        inv = int(pg_cur.fetchone()["inv"])
        reporte["constraints"] = {
            "fks": int(crow["fks_tot"]),
            "checks": int(crow["chks_tot"]),
            "no_validadas": inv,
        }
        if inv != 0:
            reporte["ok"] = False
            reporte["errores"].append(f"Constraints no validadas: {inv}")

        # Prueba en vivo del trigger de inmutabilidad (dentro de SAVEPOINT con ROLLBACK, cero residuos)
        trig_ok = False
        try:
            pg_cur.execute("SAVEPOINT sp_trig_test")
            pg_cur.execute(
                """INSERT INTO predicciones_capturas
                   (capture_uid, game_id, fecha_partido, prediccion_at, mercado, seleccion,
                    probabilidad_modelo, model_version, config_version, estado_temporal, payload_reproducible_json)
                   VALUES ('__test_trig_v2__', 'g_test', CURRENT_DATE, NOW(), '1X2', 'Local',
                           0.65, 'v1', 'c1', 'PRE', '{}'::jsonb)
                   RETURNING id"""
            )
            tid = pg_cur.fetchone()["id"]
            # 1) UPDATE normal debe fallar
            blocked = False
            try:
                pg_cur.execute("SAVEPOINT sp_upd_block")
                pg_cur.execute("UPDATE predicciones_capturas SET seleccion='Empate' WHERE id=%s", (tid,))
            except psycopg.errors.RestrictViolation:
                blocked = True
                pg_cur.execute("ROLLBACK TO SAVEPOINT sp_upd_block")
            # 2) UPDATE con SET LOCAL app.allow_pred_cap_migration='on' debe permitirse
            bypass_ok = False
            if blocked:
                pg_cur.execute("SET LOCAL app.allow_pred_cap_migration = 'on'")
                pg_cur.execute("UPDATE predicciones_capturas SET seleccion='Empate' WHERE id=%s", (tid,))
                bypass_ok = True
            trig_ok = blocked and bypass_ok
        finally:
            pg_cur.execute("ROLLBACK TO SAVEPOINT sp_trig_test")
            pg_cur.execute("RELEASE SAVEPOINT sp_trig_test")
        pg_conn.rollback()
        reporte["trigger_inmutabilidad_ok"] = trig_ok
        if not trig_ok:
            reporte["ok"] = False
            reporte["errores"].append("Trigger de inmutabilidad en predicciones_capturas falló prueba")

        # Benchmarks rápidos EXPLAIN (ANALYZE, BUFFERS)
        benchmarks: dict[str, str] = {}
        bench_sqls = {
            "agente_por_fecha": "EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM agente_picks WHERE fecha = CURRENT_DATE ORDER BY CASE WHEN UPPER(rol)='PICK_ESTRELLA' THEN 0 ELSE 1 END, id DESC",
            "odds_ultimo_snap": "EXPLAIN (ANALYZE, BUFFERS) SELECT DISTINCT ON (mercado, seleccion, COALESCE(linea,-999.0::numeric), bookmaker) mercado, seleccion, cuota, captured_at_utc FROM odds_snapshots WHERE fecha = DATE '2026-12-22' AND game_id = '704843' AND mercado IS NOT NULL ORDER BY mercado, seleccion, COALESCE(linea,-999.0::numeric), bookmaker, captured_at_utc DESC",
            "picks_pendientes": "EXPLAIN (ANALYZE, BUFFERS) SELECT id, game_id, mercado, seleccion FROM picks WHERE resultado IN ('PENDIENTE','REVISION_MANUAL')",
            "memoria_liga_mkt": "EXPLAIN (ANALYZE, BUFFERS) SELECT liga, mercado_canonico, COUNT(*) FILTER (WHERE resultado='GANADA') AS g, COUNT(*) FILTER (WHERE resultado='PERDIDA') AS p FROM picks WHERE resultado IN ('GANADA','PERDIDA') GROUP BY 1, 2",
        }
        for bname, bq in bench_sqls.items():
            pg_cur.execute(bq)
            plan_lines = [r["QUERY PLAN"] for r in pg_cur.fetchall()]
            exec_line = next((l for l in plan_lines if "Execution Time" in l), plan_lines[-1])
            scan_line = next((l for l in plan_lines if "Scan" in l), plan_lines[0])
            benchmarks[bname] = f"{exec_line.strip()} | {scan_line.strip()}"
        reporte["benchmarks"] = benchmarks

    return reporte


def main() -> int:
    ap = argparse.ArgumentParser(description="ETL SQLite -> PostgreSQL 16 (Futbol Parley Lab)")
    ap.add_argument("--sqlite", required=True, help="Ruta al archivo SQLite historial.db (o backup)")
    ap.add_argument("--pg-dsn", default=os.getenv("PG_DSN", ""), help="PostgreSQL DSN")
    ap.add_argument("--schema-sql", default=str(DEFAULT_SCHEMA_SQL), help="Ruta al DDL PostgreSQL V2")
    ap.add_argument("--truncate", action="store_true", help="Vaciar tablas destino en Postgres antes de cargar (solo staging)")
    ap.add_argument("--verify-only", action="store_true", help="Solo correr verificación de paridad sin cargar datos")
    args = ap.parse_args()

    if not args.pg_dsn:
        print("ERROR: especifica --pg-dsn o la variable PG_DSN", file=sys.stderr)
        return 2

    sq_path = Path(args.sqlite).resolve()
    if not sq_path.exists():
        print(f"ERROR: no existe {sq_path}", file=sys.stderr)
        return 2

    t0 = time.perf_counter()
    sqlite_conn = sqlite3.connect(f"file:{sq_path}?mode=ro&immutable=1", uri=True)
    pg_conn = psycopg.connect(args.pg_dsn)

    try:
        if not args.verify_only:
            sec_tables, sec_constraints = _split_schema_sections(Path(args.schema_sql))
            print("[1/5] Aplicando esquema base PostgreSQL (tablas)...")
            with pg_conn.cursor() as cur:
                cur.execute(sec_tables)
            pg_conn.commit()

            particiones = _crear_particiones_odds(pg_conn, sqlite_conn)
            print(f"      Particiones odds_snapshots listas: {', '.join(particiones)}")

            if args.truncate:
                print("[2/5] Limpiando tablas destino (--truncate)...")
                with pg_conn.cursor() as cur:
                    cur.execute("SET LOCAL app.allow_pred_cap_migration = 'on'")
                    tbl_list = ", ".join(f'"{t}"' for t in reversed(TABLAS_ORDEN))
                    cur.execute(f"TRUNCATE TABLE {tbl_list} RESTART IDENTITY CASCADE")
                pg_conn.commit()

            print("[3/5] Cargando las 25 tablas en orden referencial...")
            stats: dict[str, Any] = {}
            for t in TABLAS_ORDEN:
                _migrar_tabla(sqlite_conn, pg_conn, t, stats)
            _sincronizar_secuencias(pg_conn)
            norm_cuota = stats.get("picks", {}).get("cuotas_0_normalizadas_a_null", 0)
            print(f"      Carga completada ({len(TABLAS_ORDEN)} tablas; picks cuota 0.0->NULL: {norm_cuota}).")

            print("[4/5] Aplicando FKs (NOT VALID + VALIDATE), CHECKs, Índices y Triggers...")
            with pg_conn.cursor() as cur:
                cur.execute(sec_constraints)
                cur.execute("ANALYZE")
            pg_conn.commit()

        print("[5/5] Verificando paridad 100%, constraints, triggers y benchmarks...")
        rep = _verificar_paridad(sqlite_conn, pg_conn)
        dur = time.perf_counter() - t0
        rep["duracion_seg"] = round(dur, 2)

        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["ok"] else 1
    finally:
        sqlite_conn.close()
        pg_conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
